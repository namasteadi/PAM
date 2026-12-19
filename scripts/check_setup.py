"""Kept for old instructions: the setup checks now live in `pam doctor`.

Run with: uv run pam doctor --deep
"""

import sys

from pam import doctor

if __name__ == "__main__":
    sys.exit(doctor.report(doctor.run(deep=True)))
