#!/usr/bin/env bash
# EmploymentMaxxing launcher for Linux (macOS uses start.command, which runs this file).
#
# What it does:
#   1. Checks for "uv", the free tool that installs Python and EmploymentMaxxing's parts.
#      If uv is missing it shows the official install command and asks before running it
#      (the answer defaults to No, and nothing is installed without a keyboard to answer).
#   2. Starts EmploymentMaxxing and opens it in your browser.
# Safe to run again: if EmploymentMaxxing is already running, it just opens your browser.
set -euo pipefail

cd "$(dirname "$0")/.."

UV_INSTALL_CMD='curl -LsSf https://astral.sh/uv/install.sh | sh'
UV_HELP_URL='https://docs.astral.sh/uv/getting-started/installation/'

find_uv() {
  if command -v uv >/dev/null 2>&1; then
    return 0
  fi
  for dir in "${HOME:-}/.local/bin" "${HOME:-}/.cargo/bin"; do
    if [ -x "$dir/uv" ]; then
      PATH="$dir:$PATH"
      export PATH
      return 0
    fi
  done
  return 1
}

if ! find_uv; then
  echo "EmploymentMaxxing needs a free tool called uv. It installs Python and everything else the app needs."
  echo "The official install command is:"
  echo
  echo "    $UV_INSTALL_CMD"
  echo
  answer="n"
  if [ -t 0 ]; then
    printf "Run it now? [y/N] "
    read -r answer || answer="n"
  else
    echo "(No keyboard input is available, so nothing will be installed.)"
  fi
  case "$answer" in
    y | Y | yes | Yes | YES)
      sh -c "$UV_INSTALL_CMD"
      if ! find_uv; then
        echo "uv was installed, but this window can't see it yet. Close this window and run the launcher again."
        exit 1
      fi
      ;;
    *)
      echo "Not installing uv. To install it yourself, run the command above in a terminal, then start"
      echo "EmploymentMaxxing again. More help: $UV_HELP_URL"
      exit 1
      ;;
  esac
fi

exec uv run employmentmaxxing serve --open "$@"
