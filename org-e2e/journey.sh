#!/usr/bin/env bash
# Called inside the disposable Linux guest or CI runner.
set -eo pipefail
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
if [[ -n "${ORG_E2E_INPUTS:-}" ]]; then
    source "$HOME/.config/tightbeam-test/env.sh"
    export NODE_PATH=/opt/e2e/playwright-1.58.2/node_modules
    mkdir "$work/source"
    tar -xf "$ORG_E2E_INPUTS/source.tar" -C "$work/source"
    echo "ATC revision $(git get-tar-commit-id < "$ORG_E2E_INPUTS/source.tar")"
    cd "$work/source"
else
    cd "$(dirname "$0")/.."
    echo "ATC revision $(git rev-parse HEAD)"
fi
export TMPDIR="$work/tmp" GIT_CONFIG_GLOBAL="$work/gitconfig"
mkdir -p "$TMPDIR"
git config --global user.email ci@example.invalid
git config --global user.name 'ATC CI'
git config --global init.defaultBranch main
python3 -m venv "$work/venv"
source "$work/venv/bin/activate"
pip install -r requirements.txt
python org-e2e/browser.py
python org-e2e/interop.py
