#!/usr/bin/env bash
# Starts a throwaway AI Council server for the browser tests: fake CLIs, a fresh database,
# its own port. Your real conversations and the real claude/codex are never touched.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
TMP="$HERE/.tmp"
rm -rf "$TMP"
mkdir -p "$TMP/codex"
echo 'model = "gpt-fake"' > "$TMP/codex/config.toml"
cat > "$TMP/config.toml" <<TOML
[server]
data_dir = "$TMP/data"
port = 8799

[providers.claude]
command = "$ROOT/backend/tests/fakes/fake_claude.py"
model = "sonnet"

[providers.codex]
command = "$ROOT/backend/tests/fakes/fake_codex.py"
TOML
export AI_COUNCIL_CONFIG="$TMP/config.toml" CODEX_HOME="$TMP/codex" PYTHONPATH="$ROOT/backend/src"
exec "$ROOT/backend/.venv/bin/python" -m council.server
