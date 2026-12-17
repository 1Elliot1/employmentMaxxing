#!/usr/bin/env bash
# The milestone gate on Linux, from a Windows machine with WSL Ubuntu (D-102).
#
#   wsl -d Ubuntu -- bash <repo>/.claude/skills/milestone-gate/scripts/linux_gate.sh <branch> [milestone]
#
# It checks out the branch's last commit in a separate Linux clone (~/emx-check), so the Windows
# checkout and its .venv are never touched, and runs run_gate.py --ci there. Commit first: changes
# that aren't committed aren't checked. E2E (Q10) is left to the Windows gate, because Chromium
# can't start in WSL without system packages that need sudo; set EMX_LINUX_E2E=1 once they're
# installed (`sudo $(uv run which playwright) install-deps chromium`) to run it here too.
set -euo pipefail

ref="${1:?usage: linux_gate.sh <branch> [milestone]}"
milestone="${2:-8}"
source_repo="$(cd "$(dirname "$0")/../../../.." && pwd)"
clone="${EMX_LINUX_CHECKOUT:-$HOME/emx-check}"
export PATH="$HOME/.local/bin:$PATH"

if ! command -v uv >/dev/null; then
    echo "linux_gate: install uv first: curl -LsSf https://astral.sh/uv/install.sh | sh" >&2
    exit 2
fi
if [ ! -d "$clone/.git" ]; then
    git clone -q "$source_repo" "$clone"
fi
cd "$clone"
git fetch -q "$source_repo" "$ref"
git checkout -q --detach FETCH_HEAD
git clean -qfdx -e .venv
echo "linux_gate: $(git log --oneline -1) on $(uname -sr)"
uv sync --locked -q
if ! command -v pwsh >/dev/null; then
    echo "linux_gate: no PowerShell (pwsh) here, so the two start.ps1 tests skip and Q4 fails;" \
        "see the milestone-gate skill's one-time setup" >&2
fi

e2e_flag="--e2e-elsewhere"
if [ "${EMX_LINUX_E2E:-0}" = "1" ]; then
    uv run playwright install chromium >/dev/null
    e2e_flag=""
fi
status=0
# This checkout's gate runner (it finds the repo from the current folder, the clone), so a branch
# made before the runner learned --e2e-elsewhere can be checked too.
uv run python "$source_repo/.claude/skills/milestone-gate/scripts/run_gate.py" \
    --milestone "$milestone" --ci $e2e_flag || status=$?
mkdir -p "$source_repo/.gate"
cp .gate/report-M"$milestone".md "$source_repo/.gate/report-M$milestone-linux.md"
echo "linux_gate: report copied to .gate/report-M$milestone-linux.md"
exit "$status"
