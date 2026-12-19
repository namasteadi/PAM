"""Run `pam serve` in the background: start at login, restart if it stops (macOS launchd).

`pam service install | uninstall | status | restart`. Linux and Windows are planned for a later release.
"""

import os
import plistlib
import subprocess
import sys
from pathlib import Path

from pam import config

LABEL = "ai.pam.server"
PLIST = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
LOG_DIR = Path.home() / "Library" / "Logs" / "pam"
LOG_FILE = LOG_DIR / "server.log"


def checkout_root() -> Path | None:
    """The git checkout PAM runs from, if it's a development install (so its .env is used)."""
    root = Path(__file__).resolve().parent.parent
    return root if (root / ".git").exists() and (root / "pyproject.toml").exists() else None


def _domain() -> str:
    return f"gui/{os.getuid()}"


def _launchctl(*args: str, check: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True, check=check)


def plist_dict() -> dict:
    workdir = checkout_root() or Path(config.CONFIG_DIR)
    path = os.pathsep.join([str(Path(sys.executable).parent), "/opt/homebrew/bin", "/usr/local/bin",
                            "/usr/bin", "/bin", "/usr/sbin", "/sbin"])
    return {
        "Label": LABEL,
        "ProgramArguments": [sys.executable, "-m", "pam", "serve"],
        "WorkingDirectory": str(workdir),
        "EnvironmentVariables": {"PATH": path, "PYTHONUNBUFFERED": "1"},
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 10,
        "StandardOutPath": str(LOG_FILE),
        "StandardErrorPath": str(LOG_FILE),
    }


def _require_macos() -> None:
    if sys.platform != "darwin":
        raise SystemExit("The background service is macOS-only for now. Run `pam serve` in a terminal instead.")


def install() -> None:
    _require_macos()
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    Path(config.CONFIG_DIR).mkdir(parents=True, exist_ok=True)
    with open(PLIST, "wb") as f:
        plistlib.dump(plist_dict(), f)
    _launchctl("bootout", f"{_domain()}/{LABEL}")
    _launchctl("bootstrap", _domain(), str(PLIST), check=True)
    print(f"Installed {LABEL}: PAM starts at login and restarts if it stops. Logs: {LOG_FILE}")


def uninstall() -> None:
    _require_macos()
    _launchctl("bootout", f"{_domain()}/{LABEL}")
    PLIST.unlink(missing_ok=True)
    print(f"Removed {LABEL}. Your memory (the database) is untouched.")


def restart() -> None:
    _require_macos()
    _launchctl("kickstart", "-k", f"{_domain()}/{LABEL}", check=True)
    print("Restarted PAM.")


def running() -> bool:
    return sys.platform == "darwin" and _launchctl("print", f"{_domain()}/{LABEL}").returncode == 0


def status() -> None:
    if not PLIST.exists():
        print("Not installed. Run: pam service install")
    else:
        print(f"Installed ({PLIST}); {'loaded' if running() else 'not loaded'}. Logs: {LOG_FILE}")
