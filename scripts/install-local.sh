#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
TARGET_DIR="${ANTIGRAVITY_PLUGINS_DIR:-$HOME/.gemini/config/plugins}/mesh-orchestrator"
BIN_DIR="$HOME/.local/bin"

mkdir -p "$TARGET_DIR" "$BIN_DIR"

if command -v rsync >/dev/null 2>&1; then
  rsync -a --delete \
    --exclude '.git' \
    --exclude '__pycache__' \
    --exclude '*.pyc' \
    --exclude '.env*' \
    --exclude 'mcp-app/node_modules' \
    "$REPO_ROOT/" "$TARGET_DIR/"
else
  rm -rf "$TARGET_DIR"
  mkdir -p "$TARGET_DIR"
  (cd "$REPO_ROOT" && tar --exclude='.git' --exclude='__pycache__' --exclude='*.pyc' --exclude='.env*' --exclude='mcp-app/node_modules' -cf - .) | (cd "$TARGET_DIR" && tar -xf -)
fi

chmod +x "$TARGET_DIR/scripts/install-local.sh"
chmod +x "$TARGET_DIR/skills/mesh-orchestrator/scripts/mesh_bridge.py"
chmod +x "$TARGET_DIR/skills/mesh-orchestrator/scripts/test_mesh_bridge.py"
chmod +x "$TARGET_DIR/dashboard/server.py"
chmod +x "$TARGET_DIR/dashboard/test_dashboard.py"
chmod +x "$TARGET_DIR/mcp-app/server.mjs"

if [ ! -d "$TARGET_DIR/mcp-app/node_modules/@modelcontextprotocol/sdk" ]; then
  if [ -d "$REPO_ROOT/mcp-app/node_modules" ]; then
    echo "Instalando dependencias de producao do MCP App..."
  fi
  (cd "$TARGET_DIR/mcp-app" && npm install --omit=dev --no-audit --no-fund >/dev/null 2>&1 || pnpm install --prod --ignore-scripts >/dev/null 2>&1 || true)
fi

cat > "$BIN_DIR/mesh-panel" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
TARGET_DIR="${ANTIGRAVITY_PLUGINS_DIR:-$HOME/.gemini/config/plugins}/mesh-orchestrator"
exec python3 "$TARGET_DIR/dashboard/server.py" "$@"
EOF
chmod +x "$BIN_DIR/mesh-panel"

echo "Plugin mesh-orchestrator instalado em: $TARGET_DIR"
echo "Atalho do painel instalado em: $BIN_DIR/mesh-panel"
