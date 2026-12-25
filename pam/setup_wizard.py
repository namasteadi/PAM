"""`pam setup`: take a fresh Mac to a running PAM in one command.

What it does, in order (each step is skipped when it's already done):

  1. checks Homebrew
  2. Postgres 18 + pgvector: installs and starts them, or reuses a server already on port 5432
  3. Ollama: installs and starts it (skipped with PAM_LLM_BACKEND=openai)
  4. picks a chat model that fits your RAM and pulls it with the embedding model
  5. writes ~/.config/pam/pam.env
  6. creates the database and its tables
  7. asks which extra sources to remember (folders, terminal history)
  8. optional web search: finds a SearXNG you already run, or starts one in Docker if you say yes
  9. installs the background service and waits for the server
 10. prints the Chrome extension steps and your pairing token

Nothing leaves your machine except the downloads from Homebrew, Ollama and (if you
choose web search) Docker Hub.
Run it again any time: it keeps what you have and fixes what's missing.
"""

import os
import shutil
import socket
import subprocess
import sys
import time

from pam import config

# Rough download sizes, so nobody is surprised by a multi-GB pull.
MODEL_TIERS = [  # (min RAM in GB, model, approx download)
    (48, "qwen3.8:27b", "about 17 GB"),
    (16, "qwen3.5:9b", "about 6 GB"),
    (0, "qwen3.5:4b", "about 3 GB"),
]
EMBED_SIZE = "about 0.3 GB"
PG_FORMULA = "postgresql@18"
STEPS = 10
SEARXNG_IMAGE = "searxng/searxng:latest"
SEARXNG_CONTAINER = "pam-searxng"
SEARXNG_PORTS = (8888, 8080)   # where a SearXNG usually listens; the first is also where we start ours


class SetupError(Exception):
    pass


# --- small helpers -------------------------------------------------------------

def say(msg: str = "") -> None:
    print(msg, flush=True)


def step(n: int, title: str) -> None:
    say(f"\n[{n}/{STEPS}] {title}")


def run(cmd: list[str], check: bool = True, quiet: bool = False) -> subprocess.CompletedProcess:
    if not quiet:
        say("  $ " + " ".join(cmd))
    return subprocess.run(cmd, check=check, text=True,
                          capture_output=quiet)


def port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.5) -> bool:
    with socket.socket() as s:
        s.settimeout(timeout)
        return s.connect_ex((host, port)) == 0


def wait_for_port(port: int, seconds: float = 30) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if port_open(port):
            return True
        time.sleep(0.5)
    return False


class Asker:
    def __init__(self, yes: bool):
        self.yes = yes

    def confirm(self, question: str, default: bool = True) -> bool:
        if self.yes or not sys.stdin.isatty():
            return default
        hint = "Y/n" if default else "y/N"
        answer = input(f"  {question} [{hint}] ").strip().lower()
        return default if not answer else answer.startswith("y")

    def text(self, question: str, default: str = "") -> str:
        if self.yes or not sys.stdin.isatty():
            return default
        answer = input(f"  {question} " + (f"[{default}] " if default else "")).strip()
        return answer or default


def ram_gb() -> float:
    try:
        if sys.platform == "darwin":
            return int(subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True)) / 2**30
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30
    except (OSError, ValueError, subprocess.CalledProcessError):
        return 8.0


def pick_model(gb: float) -> tuple[str, str]:
    for min_gb, model, size in MODEL_TIERS:
        if gb >= min_gb:
            return model, size
    return MODEL_TIERS[-1][1:]


def read_env(path: str) -> dict[str, str]:
    out: dict[str, str] = {}
    if os.path.exists(path):
        for line in open(path):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out


def write_env(path: str, values: dict[str, str]) -> None:
    """Merge values into the settings file, keeping keys the user added by hand."""
    merged = read_env(path) | values
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    lines = ["# PAM settings, written by `pam setup`. Edit freely; see .env.example in the repo for all options.",
             *(f"{k}={v}" for k, v in sorted(merged.items())), ""]
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write("\n".join(lines))


def brew(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return run(["brew", *args], check=check)


def brew_installed(formula: str) -> bool:
    return run(["brew", "list", "--versions", formula], check=False, quiet=True).returncode == 0


# --- the steps -------------------------------------------------------------------

def check_brew(use_brew: bool) -> None:
    if not use_brew:
        say("  skipped (--no-brew): install Postgres + pgvector and Ollama yourself")
        return
    if sys.platform != "darwin":
        raise SetupError("pam setup installs things with Homebrew on macOS. On other systems, install "
                         "Postgres + pgvector and Ollama yourself, then run `pam setup --no-brew`.")
    if not shutil.which("brew"):
        raise SetupError('Homebrew is missing. Install it from https://brew.sh, then run `pam setup` again:\n'
                         '  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"')
    say("  ok  Homebrew " + run(["brew", "--version"], quiet=True).stdout.split("\n")[0].split()[-1])


def setup_postgres(use_brew: bool, db_url: str) -> None:
    import psycopg

    if port_open(5432):
        say("  A Postgres server is already running on port 5432; PAM will use it.")
        try:
            with psycopg.connect(db_url.rsplit("/", 1)[0] + "/postgres", connect_timeout=3) as conn:
                version = conn.execute("SHOW server_version").fetchone()[0]
                has_vec = conn.execute("SELECT 1 FROM pg_available_extensions WHERE name = 'vector'").fetchone()
        except psycopg.OperationalError as e:
            raise SetupError(f"Can't log in to the Postgres on port 5432: {str(e).strip()}\n"
                             "Set PAM_DATABASE_URL in ~/.config/pam/pam.env to a URL that works, "
                             "then run `pam setup` again.") from e
        say(f"  ok  Postgres {version}")
        if not has_vec:
            if not use_brew:
                raise SetupError("pgvector is not installed for this Postgres: https://github.com/pgvector/pgvector")
            say(f"  pgvector is missing for Postgres {version}.")
            brew("install", "pgvector")
            say("  If Postgres still can't find pgvector, your server isn't a Homebrew one: "
                "see https://github.com/pgvector/pgvector#installation")
        return
    if not use_brew:
        raise SetupError("No Postgres on port 5432. Start one with pgvector installed, then run setup again.")
    for formula in (PG_FORMULA, "pgvector"):
        if not brew_installed(formula):
            brew("install", formula)
    brew("services", "start", PG_FORMULA)
    if not wait_for_port(5432, 30):
        raise SetupError(f"Postgres didn't start. Look at `brew services info {PG_FORMULA}`.")
    say(f"  ok  {PG_FORMULA} running")


def setup_ollama(use_brew: bool) -> None:
    if config.LLM_BACKEND == "openai":
        say(f"  skipped: using your OpenAI-compatible server at {config.LLM_BASE_URL}")
        return
    if port_open(11434):
        say("  ok  Ollama is running")
        return
    if not use_brew:
        raise SetupError("Ollama isn't running on port 11434. Install it from https://ollama.com and start it.")
    if not shutil.which("ollama") and not brew_installed("ollama"):
        brew("install", "ollama")
    brew("services", "start", "ollama")
    if not wait_for_port(11434, 30):
        raise SetupError("Ollama didn't start. Try `ollama serve` in a terminal to see why.")
    say("  ok  Ollama running")


def setup_models(ask: Asker, chosen: str | None, current: str | None) -> str:
    gb = ram_gb()
    model, size = pick_model(gb)
    if chosen:
        model, size = chosen, "size varies"
    elif current:
        model, size = current, "already chosen"
    say(f"  This Mac has {gb:.0f} GB of memory. Chat model: {model} ({size}).")
    if not chosen and not current:
        others = ", ".join(m for _, m, _ in MODEL_TIERS if m != model)
        say(f"  (Others: {others}. Change it later with PAM_CHAT_MODEL in ~/.config/pam/pam.env.)")
    if config.LLM_BACKEND == "openai":
        say(f"  Load {model} (or any chat model) and nomic-embed-text in your model server.")
        return model
    if not ask.confirm(f"Download {model} and nomic-embed-text ({EMBED_SIZE}) now?"):
        say(f"  skipped: run `ollama pull {model}` and `ollama pull {config.EMBED_MODEL}` later")
        return model
    for name in (config.EMBED_MODEL, model):
        run(["ollama", "pull", name])
    return model


def setup_sources(ask: Asker, env: dict[str, str]) -> dict[str, str]:
    out: dict[str, str] = {}
    say("  PAM always remembers pages you read in Chrome (with the extension). It can also remember:")
    dirs = ask.text("Folders of notes or docs to watch (comma-separated, blank for none):",
                    env.get("PAM_WATCH_DIRS", ""))
    if dirs:
        out["PAM_WATCH_DIRS"] = dirs
    if ask.confirm("Your zsh terminal history, one summary per hour?",
                   default=env.get("PAM_TERMINAL_HISTORY") == "1"):
        out["PAM_TERMINAL_HISTORY"] = "1"
        say("  Add `setopt EXTENDED_HISTORY` to ~/.zshrc so commands get timestamps.")
    say("  Git commits: run `pam git install-hook ~/code/my-repo` for each repo you want remembered.")
    return out


def searxng_works(url: str) -> bool:
    """True if a SearXNG at url answers a JSON search (the format PAM needs)."""
    from pam import web

    return web.status_at(url)


def find_searxng() -> str | None:
    for port in SEARXNG_PORTS:
        url = f"http://127.0.0.1:{port}"
        if port_open(port) and searxng_works(url):
            return url
    return None


def searxng_settings() -> str:
    """A minimal settings.yml: SearXNG's defaults plus JSON output, local use, no rate limiter."""
    import secrets

    return (
        "# Written by `pam setup` for PAM's web search. SearXNG docs: https://docs.searxng.org\n"
        "use_default_settings: true\n"
        "general:\n  instance_name: PAM search\n"
        f"server:\n  secret_key: \"{secrets.token_hex(32)}\"\n  limiter: false\n  image_proxy: false\n"
        "search:\n  safe_search: 1\n  formats:\n    - html\n    - json\n"
    )


def docker_ready() -> bool:
    return bool(shutil.which("docker")) and run(["docker", "info"], check=False, quiet=True).returncode == 0


def start_searxng_docker(port: int = SEARXNG_PORTS[0]) -> str:
    """Run SearXNG in Docker on 127.0.0.1:port, restarting with Docker. Returns its URL."""
    conf = os.path.join(config.CONFIG_DIR, "searxng")
    os.makedirs(conf, mode=0o700, exist_ok=True)
    settings = os.path.join(conf, "settings.yml")
    if not os.path.exists(settings):
        with open(settings, "w") as f:
            f.write(searxng_settings())
    run(["docker", "rm", "-f", SEARXNG_CONTAINER], check=False, quiet=True)
    run(["docker", "run", "-d", "--name", SEARXNG_CONTAINER, "--restart", "unless-stopped",
         "-p", f"127.0.0.1:{port}:8080", "-v", f"{conf}:/etc/searxng", SEARXNG_IMAGE])
    url = f"http://127.0.0.1:{port}"
    end = time.monotonic() + 60
    while time.monotonic() < end:
        if port_open(port) and searxng_works(url):
            return url
        time.sleep(1)
    raise SetupError(f"SearXNG didn't answer at {url}. See `docker logs {SEARXNG_CONTAINER}`.")


def web_alerts_choice(ask: Asker, env: dict[str, str]) -> dict[str, str]:
    """Web alerts send a generic query per commit/file you change, so they're opt-in."""
    on = env.get("PAM_WEB_ALERTS") == "1"
    if ask.confirm("Also check the web when you commit or edit, and tell you if it already exists there? "
                   "(sends a short generic query, at most 6 an hour)", default=on):
        return {} if on else {"PAM_WEB_ALERTS": "1"}
    return {"PAM_WEB_ALERTS": "0"} if on else {}


def setup_web(ask: Asker, env: dict[str, str]) -> dict[str, str]:
    """Optional web search. Returns the settings to write ({} = leave as is)."""
    current = env.get("PAM_SEARXNG_URL")
    if current and searxng_works(current):
        say(f"  ok  web search through SearXNG at {current}")
        return web_alerts_choice(ask, env)
    if current:
        say(f"  PAM_SEARXNG_URL={current} doesn't answer JSON searches.")
    if found := find_searxng():
        if ask.confirm(f"Found SearXNG at {found}. Use it so PAM can search the web?", default=True):
            say(f"  ok  web search through {found} (only search words leave this Mac)")
            return {"PAM_SEARXNG_URL": found} | web_alerts_choice(ask, env)
        return {}
    say("  PAM can look things up online through SearXNG, a private metasearch engine you run yourself.")
    say("  Only your search words leave this Mac; web results are never saved to memory.")
    if docker_ready():
        port = next((p for p in SEARXNG_PORTS + (8889, 8890) if not port_open(p)), None)
        if port and ask.confirm(f"Start SearXNG in Docker on 127.0.0.1:{port}? (downloads about 0.2 GB)",
                                default=False):
            url = start_searxng_docker(port)
            say(f"  ok  SearXNG running at {url} (container {SEARXNG_CONTAINER}, restarts with Docker)")
            return {"PAM_SEARXNG_URL": url} | web_alerts_choice(ask, env)
    say("  skipped. To add it later, see README \"Search the web\", then run `pam setup` again.")
    return {}


def extension_dir() -> str | None:
    """Copy the Chrome extension to ~/.config/pam/chrome-extension (a path that survives upgrades)."""
    from pam import service

    candidates = []
    if root := service.checkout_root():
        candidates.append(os.path.join(root, "extension"))
    candidates.append(os.path.join(os.path.dirname(__file__), "_extension"))
    src = next((c for c in candidates if os.path.exists(os.path.join(c, "manifest.json"))), None)
    if not src:
        return None
    dest = os.path.join(config.CONFIG_DIR, "chrome-extension")
    shutil.copytree(src, dest, dirs_exist_ok=True)
    return dest


CHROME_APP = "Google Chrome.app"
CHROME_URL = "https://www.google.com/chrome"


def find_chrome(dirs: list[str] | None = None) -> str | None:
    """Path to Google Chrome if it's in /Applications or ~/Applications, else None."""
    dirs = dirs if dirs is not None else ["/Applications", os.path.expanduser("~/Applications")]
    for d in dirs:
        path = os.path.join(d, CHROME_APP)
        if os.path.isdir(path):
            return path
    return None


def chrome_notice(dirs: list[str] | None = None) -> list[str]:
    """Lines to print when Chrome is missing; empty when it's installed."""
    if find_chrome(dirs):
        return []
    return ["  Chrome isn't in /Applications or ~/Applications. PAM still remembers your git commits",
            f"  and the folders you chose, but web pages need Chrome: {CHROME_URL}",
            "  Brave, Edge and Arc also load unpacked extensions, so they work too."]


def wait_for_server(seconds: float = 45) -> bool:
    import httpx

    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            if httpx.get(f"http://127.0.0.1:{config.PORT}/health", timeout=2).json().get("ok"):
                return True
        except Exception:
            pass
        time.sleep(1)
    return False


def main(yes: bool = False, model: str | None = None, use_brew: bool = True, service_install: bool = True) -> int:
    from pam import migrate, service

    ask = Asker(yes)
    env_path = config.CONFIG_FILE
    env = read_env(env_path)
    db_url = env.get("PAM_DATABASE_URL") or config.DATABASE_URL
    say("Setting up PAM. Everything it remembers stays on this Mac.")
    if os.path.exists(".env") and service.checkout_root():
        say("Note: this folder's .env is loaded too, and its values win over ~/.config/pam/pam.env.")
    try:
        step(1, "Homebrew")
        check_brew(use_brew)

        step(2, "Postgres + pgvector")
        setup_postgres(use_brew, db_url)

        step(3, "Ollama")
        setup_ollama(use_brew)

        step(4, "Models")
        chat_model = setup_models(ask, model, env.get("PAM_CHAT_MODEL"))

        step(5, "Settings")
        values = {"PAM_DATABASE_URL": db_url, "PAM_CHAT_MODEL": chat_model,
                  "PAM_NOTIFY_CHANNELS": env.get("PAM_NOTIFY_CHANNELS", "macos")}
        write_env(env_path, values)
        say(f"  ok  {env_path}")

        step(6, "Database")
        if migrate.create_database(db_url):
            say("  created database " + db_url.rsplit("/", 1)[1])
        applied = migrate.migrate(db_url)
        say(f"  ok  {len(applied)} migration(s) applied" if applied else "  ok  tables up to date")

        step(7, "What to remember")
        extra = setup_sources(ask, env)
        if extra:
            write_env(env_path, extra)

        step(8, "Web search (optional)")
        if web_values := setup_web(ask, env):
            write_env(env_path, web_values)

        step(9, "Background service")
        token = config.api_token()
        if service_install and sys.platform == "darwin":
            service.install()
            if wait_for_server():
                say(f"  ok  PAM is running at http://127.0.0.1:{config.PORT} and starts at login")
            else:
                say(f"  PAM didn't answer yet. Check `pam doctor` and {service.LOG_FILE}")
        else:
            say("  skipped: start PAM with `pam serve`")

        step(10, "Chrome extension")
        for line in chrome_notice():
            say(line)
        ext = extension_dir()
        say("  1. Open chrome://extensions and turn on Developer mode (top right).")
        say(f"  2. Click 'Load unpacked' and choose: {ext or 'the extension/ folder of the PAM repo'}")
        say("  3. Click the PAM icon, open Settings, and paste this token:")
        say(f"\n     {token}\n")
        say("  (Print it again any time with `pam token`.)")
    except SetupError as e:
        say(f"\nSetup stopped: {e}")
        return 1
    except subprocess.CalledProcessError as e:
        say(f"\nSetup stopped: `{' '.join(e.cmd)}` failed (exit {e.returncode}). Fix that and run `pam setup` again.")
        return 1

    say("\nDone. Browse as usual; PAM tells you when you're repeating past work.")
    say("Try: pam recall \"something you read today\"   |   pam ask \"what did I do yesterday?\"   |   pam doctor")
    if read_env(env_path).get("PAM_SEARXNG_URL") or os.getenv("PAM_SEARXNG_URL"):
        say("     pam web \"anything\"   |   pam recall --web \"...\"   (web search is on)")
    return 0
