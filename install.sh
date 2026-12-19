#!/usr/bin/env bash
# PAM installer: curl -fsSL https://raw.githubusercontent.com/namasteadi/PAM/main/install.sh | bash
#
# 1. installs uv (Astral's Python tool manager) if it's missing
# 2. installs PAM as a command-line tool: uv tool install pam-memory
# 3. runs `pam setup`, which installs Postgres + pgvector and Ollama with Homebrew,
#    downloads the models, and starts PAM in the background
#
# Read it first if you like: every step prints what it runs. Re-running it is safe.
set -euo pipefail

say() { printf '\033[1m%s\033[0m\n' "$*"; }

if [[ "$(uname -s)" != "Darwin" ]]; then
  say "PAM v0.1 supports macOS. Linux and Windows are planned: vote on the pinned issue at"
  say "https://github.com/namasteadi/PAM/issues"
  exit 1
fi

if ! command -v brew >/dev/null 2>&1; then
  say "PAM uses Homebrew to install Postgres and Ollama. Install it first (https://brew.sh):"
  echo '  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"'
  say "then run this installer again."
  exit 1
fi

if ! command -v uv >/dev/null 2>&1; then
  say "Installing uv..."
  brew install uv
fi

say "Installing PAM..."
if ! uv tool install --upgrade --python 3.12 pam-memory; then
  say "PyPI install failed; installing from GitHub instead."
  uv tool install --upgrade --python 3.12 "git+https://github.com/namasteadi/PAM.git"
fi
uv tool update-shell >/dev/null 2>&1 || true
export PATH="$HOME/.local/bin:$PATH"

say "Setting up PAM..."
# stdin is the curl pipe; give the wizard the terminal so it can ask questions.
if [[ -r /dev/tty ]]; then
  pam setup "$@" < /dev/tty
else
  pam setup --yes "$@"
fi
