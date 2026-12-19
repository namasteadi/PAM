"""Build the Chrome Web Store upload: dist/pam-chrome-extension-<version>.zip.

    uv run python scripts/build_extension_zip.py

Zips extension/ with manifest.json at the top level (what the store expects),
leaves out dot-files, and checks the manifest has what the store asks for.
"""

import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXT = ROOT / "extension"
DIST = ROOT / "dist"


def main() -> int:
    manifest = json.loads((EXT / "manifest.json").read_text())
    problems = []
    if manifest.get("manifest_version") != 3:
        problems.append("manifest_version must be 3")
    if len(manifest.get("description", "")) > 132:
        problems.append("description is over 132 characters")
    for size, path in manifest.get("icons", {}).items():
        if not (EXT / path).is_file():
            problems.append(f"icon {size} missing: {path}")
    if "128" not in manifest.get("icons", {}):
        problems.append("a 128px icon is required")
    if problems:
        print("Not building:\n  " + "\n  ".join(problems), file=sys.stderr)
        return 1

    files = sorted(p for p in EXT.rglob("*") if p.is_file() and not any(part.startswith(".") for part in p.relative_to(EXT).parts))
    DIST.mkdir(exist_ok=True)
    out = DIST / f"pam-chrome-extension-{manifest['version']}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for p in files:
            # Fixed timestamp so the same source gives the same zip.
            info = zipfile.ZipInfo(str(p.relative_to(EXT)), date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, p.read_bytes())
    print(f"{out.relative_to(ROOT)}  ({len(files)} files, {out.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
