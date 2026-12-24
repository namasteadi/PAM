"""`pam doctor`: check every piece PAM needs, and say how to fix what's broken.

Each check prints ok / warn / FAIL with one line of detail and, when something is
wrong, the exact command that fixes it. `--deep` also asks the chat model a
question and runs a vector search, which takes a few seconds more.
"""

import os
import platform
import shutil
import sys
from dataclasses import dataclass

import httpx

from pam import config


@dataclass
class Result:
    status: str          # "ok", "warn" or "fail"
    name: str
    detail: str
    fix: str = ""


def _ok(name, detail):
    return Result("ok", name, detail)


def _warn(name, detail, fix=""):
    return Result("warn", name, detail, fix)


def _fail(name, detail, fix=""):
    return Result("fail", name, detail, fix)


def check_python() -> Result:
    v = sys.version_info
    if v < (3, 12):
        return _fail("python", f"{v.major}.{v.minor} (need 3.12+)", "uv python install 3.12")
    return _ok("python", f"{v.major}.{v.minor}.{v.micro}")


def check_platform() -> Result:
    if sys.platform == "darwin":
        chip = "Apple Silicon" if platform.machine() == "arm64" else platform.machine()
        return _ok("macOS", f"{platform.mac_ver()[0]} on {chip}")
    return _warn("platform", f"{sys.platform}: PAM is tested on macOS only for now",
                 "Linux and Windows are planned; vote on the pinned GitHub issue")


def check_config() -> Result:
    if os.path.exists(config.CONFIG_FILE):
        extra = " (./.env also loaded, and wins)" if os.path.exists(".env") else ""
        return _ok("config", config.CONFIG_FILE + extra)
    if os.path.exists(".env"):
        return _ok("config", "./.env (development checkout)")
    return _warn("config", "no settings file yet; using defaults", "pam setup")


def check_postgres() -> Result:
    import psycopg

    try:
        with psycopg.connect(config.DATABASE_URL, connect_timeout=3) as conn:
            version = conn.execute("SHOW server_version").fetchone()[0]
            vec = conn.execute(
                "SELECT installed_version, default_version FROM pg_available_extensions WHERE name = 'vector'"
            ).fetchone()
    except psycopg.OperationalError as e:
        msg = str(e).strip().splitlines()[0]
        if "does not exist" in msg:
            return _fail("postgres", msg, "pam migrate --create")
        return _fail("postgres", f"can't connect to {config.DATABASE_URL}: {msg}",
                     "brew services start postgresql@18")
    if not vec:
        return _fail("pgvector", f"Postgres {version} has no pgvector extension", "brew install pgvector")
    return _ok("postgres", f"{version}, pgvector {vec[0] or vec[1]}")


def check_migrations() -> Result:
    import psycopg

    from pam import migrate

    try:
        with psycopg.connect(config.DATABASE_URL, connect_timeout=3, autocommit=True) as conn:
            todo = migrate.pending(conn)
    except psycopg.Error as e:
        return _fail("schema", f"can't read: {str(e).strip().splitlines()[0]}", "pam migrate")
    if todo:
        return _fail("schema", f"{len(todo)} migration(s) not applied: {', '.join(todo)}", "pam migrate")
    return _ok("schema", f"up to date ({len(migrate.available())} migrations)")


def _model_present(name: str, have: list[str]) -> bool:
    want = name if ":" in name else name + ":latest"
    return any(h == name or h == want for h in have)


def check_models() -> list[Result]:
    from pam import models

    where = config.OLLAMA_HOST if config.LLM_BACKEND == "ollama" else config.LLM_BASE_URL
    try:
        have = models.list_models()
    except Exception as e:
        fix = ("brew services start ollama" if config.LLM_BACKEND == "ollama"
               else f"start your model server so it answers at {config.LLM_BASE_URL}")
        return [_fail("model server", f"{config.LLM_BACKEND} at {where}: {type(e).__name__}: {str(e)[:120]}", fix)]
    out = [_ok("model server", f"{config.LLM_BACKEND} at {where}")]
    for role, name in (("chat model", config.CHAT_MODEL), ("embed model", config.EMBED_MODEL)):
        if config.LLM_BACKEND != "ollama" or _model_present(name, have):
            out.append(_ok(role, name))
        else:
            out.append(_fail(role, f"{name} is not pulled", f"ollama pull {name}"))
    return out


MIN_FREE_GB = 10


def check_disk() -> Result:
    folder = os.path.expanduser("~/.ollama")
    probe = folder
    while not os.path.exists(probe) and probe != os.path.dirname(probe):
        probe = os.path.dirname(probe)  # not created yet: measure the volume it will live on
    free = shutil.disk_usage(probe).free / 2**30
    if free < MIN_FREE_GB:
        return _warn("disk space", f"{free:.1f} GB free for models in {folder} (want {MIN_FREE_GB}+ GB)",
                     "free up disk space, or remove unused models: ollama rm <model>")
    return _ok("disk space", f"{free:.0f} GB free for models in {folder}")


def check_memory() -> Result:
    from pam import setup_wizard

    gb = setup_wizard.ram_gb()
    tiers = [m for _, m, _ in setup_wizard.MODEL_TIERS]
    if config.CHAT_MODEL not in tiers:
        return _ok("memory", f"{gb:.0f} GB RAM; skipped model check, {config.CHAT_MODEL} isn't a recognized model")
    suggested = setup_wizard.pick_model(gb)[0]
    if tiers.index(config.CHAT_MODEL) < tiers.index(suggested):  # tiers run largest first
        return _warn("memory", f"{config.CHAT_MODEL} is large for {gb:.0f} GB RAM (suggested: {suggested})",
                     "use a smaller model: pam setup --model qwen3.5:4b")
    return _ok("memory", f"{gb:.0f} GB RAM is enough for {config.CHAT_MODEL}")


def check_embedding() -> Result:
    from pam import models

    try:
        vec = models.embed(config.EMBED_MODEL, "search_query: pam doctor")
    except Exception as e:
        return _fail("embedding", f"{type(e).__name__}: {str(e)[:120]}", f"ollama pull {config.EMBED_MODEL}")
    if len(vec) != config.EMBED_DIM:
        return _fail("embedding", f"{config.EMBED_MODEL} gives {len(vec)} numbers, PAM needs {config.EMBED_DIM}",
                     "use nomic-embed-text (PAM_EMBED_MODEL)")
    return _ok("embedding", f"{len(vec)} dims")


def check_chat() -> Result:
    from pam import models

    try:
        resp = models.chat(model=config.CHAT_MODEL, think=False, timeout=120,
                           messages=[{"role": "user", "content": "Reply with exactly one word: hello"}],
                           options={"temperature": 0, "num_predict": 20})
    except Exception as e:
        return _fail("chat", f"{type(e).__name__}: {str(e)[:120]}", f"ollama pull {config.CHAT_MODEL}")
    text = (resp.message.content or "").strip()
    return _ok("chat", f"{config.CHAT_MODEL} replied {text[:40]!r}") if text else _fail("chat", "empty reply")


def check_token() -> Result:
    if os.getenv("PAM_API_TOKEN"):
        return _ok("API token", "from PAM_API_TOKEN")
    if os.path.exists(config.API_TOKEN_FILE):
        mode = os.stat(config.API_TOKEN_FILE).st_mode & 0o777
        if mode & 0o077:
            return _warn("API token", f"{config.API_TOKEN_FILE} is readable by others ({oct(mode)})",
                         f"chmod 600 {config.API_TOKEN_FILE}")
        return _ok("API token", config.API_TOKEN_FILE)
    return _warn("API token", "not created yet", "pam token")


def check_service() -> Result:
    if sys.platform != "darwin":
        return _warn("service", "background service is macOS-only for now", "run `pam serve` yourself")
    from pam import service

    if not os.path.exists(service.PLIST):
        return _warn("service", "not installed (PAM won't start at login)", "pam service install")
    if not service.running():
        return _fail("service", f"installed but not running; see {service.LOG_FILE}", "pam service restart")
    return _ok("service", f"{service.LABEL} running")


def check_server() -> Result:
    url = f"http://127.0.0.1:{config.PORT}/health"
    try:
        token = os.getenv("PAM_API_TOKEN") or (
            open(config.API_TOKEN_FILE).read().strip() if os.path.exists(config.API_TOKEN_FILE) else "")
        r = httpx.get(url, timeout=3, headers={"X-PAM-Token": token})
        data = r.json()
    except Exception as e:
        return _fail("server", f"{url}: {type(e).__name__}", "pam service restart")
    if not data.get("ok"):
        return _fail("server", f"{url} answered {r.status_code}", "pam service restart")
    if not data.get("paired"):
        return _warn("server", "running, but this machine's token doesn't match it", "pam service restart")
    return _ok("server", f"listening on {config.HOST}:{config.PORT}")


def check_web() -> Result:
    from pam import setup_wizard, web

    if not web.enabled():
        if found := setup_wizard.find_searxng():  # a SearXNG already running is one setting away
            return _warn("web search", f"off, but SearXNG is running at {found}",
                         f"pam setup (or add PAM_SEARXNG_URL={found} to {config.CONFIG_FILE})")
        return _ok("web search", "off (optional: `pam setup` can set it up)")
    ok, detail = web.status()
    return _ok("web search", detail) if ok else _fail("web search", detail, "start SearXNG, or unset PAM_SEARXNG_URL")


def check_privacy() -> list[Result]:
    out = []
    if config.HOST not in ("127.0.0.1", "localhost", "::1"):
        out.append(_warn("privacy", f"PAM_HOST={config.HOST}: reachable from other machines", "PAM_HOST=127.0.0.1"))
    if config.JEV_MODE != "off":
        out.append(_warn("privacy", f"PAM_JEV={config.JEV_MODE}: page text is sent to {config.JEV_URL}",
                         "PAM_JEV=off"))
    if config.LLM_BACKEND == "openai" and not any(h in config.LLM_BASE_URL for h in ("localhost", "127.0.0.1")):
        out.append(_warn("privacy", f"model server {config.LLM_BASE_URL} is not on this machine"))
    if config.SEARXNG_URL:
        from pam import web

        where = "your local SearXNG" if web.is_local() else f"SearXNG at {config.SEARXNG_URL} (not this machine)"
        out.append(_warn("privacy", f"web search on: search words (never memory) go to {where}, "
                                    "which asks public search engines")
                   if not web.is_local() else _ok("privacy", f"memory stays here; web searches go via {where}"))
        if config.WEB_ALERTS:
            out.append(_ok("privacy", "web alerts on: a generic query per new "
                                      f"{'/'.join(sorted(config.WEB_ALERT_SOURCES))} item, at most "
                                      f"{config.WEB_ALERT_MAX_PER_HOUR}/hour"))
    return out or [_ok("privacy", "everything stays on this machine")]


def run(deep: bool = False) -> list[Result]:
    results = [check_python(), check_platform(), check_config()]
    pg = check_postgres()
    results.append(pg)
    if pg.status == "ok":
        results.append(check_migrations())
    results += [check_disk(), check_memory()]
    model_results = check_models()
    results += model_results
    if model_results[0].status == "ok":
        results.append(check_embedding())
        if deep:
            results.append(check_chat())
    results += [check_token(), check_service(), check_server(), check_web(), *check_privacy()]
    return results


def report(results: list[Result]) -> int:
    marks = {"ok": "ok  ", "warn": "warn", "fail": "FAIL"}
    for r in results:
        print(f"{marks[r.status]}  {r.name:<13} {r.detail}")
        if r.fix:
            print(f"      {'':<13} fix: {r.fix}")
    fails = sum(r.status == "fail" for r in results)
    warns = sum(r.status == "warn" for r in results)
    print()
    print("All good." if not fails and not warns else f"{fails} problem(s), {warns} warning(s).")
    return 1 if fails else 0
