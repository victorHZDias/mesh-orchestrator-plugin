#!/usr/bin/env bash
# Instala o protocolo do Orquestrador da Malha em QUALQUER sessao Qoder deste host.
# Idempotente: pode rodar de novo a qualquer momento. Backup do settings.json antes de mexer.
#
#   ./install-session-protocol.sh                 # instala hook + registro em ~/.qoder/settings.json
#   ./install-session-protocol.sh --dry-run       # so mostra o que faria
#   ./install-session-protocol.sh --fetch         # forcou o cache do protocolo via GitHub
#   ./install-session-protocol.sh --sync-protocol # sobrescreve o protocolo local com o do repo
#   ./install-session-protocol.sh --on vps-atraimais   # replica em outro host via ssh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PLUGIN_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
HOOK_SRC="$PLUGIN_ROOT/scripts/hooks/orquestrador-session-start.py"
PROTO_SRC="$PLUGIN_ROOT/rules/ORQUESTRADOR.md"

DRY=0 FETCH=0 SYNC=0 REMOTE=""
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY=1 ;;
    --fetch) FETCH=1 ;;
    --sync-protocol) SYNC=1 ;;
    --on) REMOTE="${2:?--on exige um host ssh}"; shift ;;
    *) echo "opcao desconhecida: $1" >&2; exit 2 ;;
  esac
  shift
done

if [ -n "$REMOTE" ]; then
  echo "Replicando para $REMOTE ..."
  ssh -o ConnectTimeout=15 "$REMOTE" 'mkdir -p /tmp/mesh-protocolo-installer'
  tar -C "$PLUGIN_ROOT" -cf - rules/ORQUESTRADOR.md scripts/hooks scripts/install-session-protocol.sh \
    | ssh -o ConnectTimeout=15 "$REMOTE" 'tar -xf - -C /tmp/mesh-protocolo-installer'
  ssh -o ConnectTimeout=15 "$REMOTE" \
    'bash /tmp/mesh-protocolo-installer/scripts/install-session-protocol.sh --fetch'
  exit $?
fi

QODER_DIR="${QODER_HOME:-$HOME/.qoder}"
HOOK_DST="$QODER_DIR/hooks/orquestrador-session-start.py"
MEM_PROTO="$QODER_DIR/memory/feedback-qoder-main-orquestrador.md"
CACHE_PROTO="$QODER_DIR/hooks/orquestrador-protocolo.md"
SETTINGS="$QODER_DIR/settings.json"

command -v python3 >/dev/null || { echo "python3 e obrigatorio" >&2; exit 1; }
[ -f "$HOOK_SRC" ] || { echo "nao encontrei $HOOK_SRC" >&2; exit 1; }

if [ "$DRY" = 1 ]; then
  echo "daria:"
  echo "  - $HOOK_SRC -> $HOOK_DST"
  echo "  - registro hooks.SessionStart[name=orquestrador-protocolo] em $SETTINGS"
  echo "  - protocolo: $([ -f "$MEM_PROTO" ] && echo "$MEM_PROTO (existe)" || echo "$CACHE_PROTO (via repo/GitHub)")"
  exit 0
fi

mkdir -p "$QODER_DIR/hooks"
if [ ! -f "$HOOK_DST" ]; then
  cp "$HOOK_SRC" "$HOOK_DST"
  echo "hook instalado em $HOOK_DST"
elif ! cmp -s "$HOOK_SRC" "$HOOK_DST"; then
  cp "$HOOK_SRC" "$HOOK_DST"
  echo "hook atualizado em $HOOK_DST"
else
  echo "hook ja em dia: $HOOK_DST"
fi

if [ -f "$PROTO_SRC" ]; then
  if [ -f "$MEM_PROTO" ] && [ "$SYNC" = 0 ]; then
    echo "protocolo local preservado (fonte primaria): $MEM_PROTO"
    echo "  repo != local: $(cmp -s "$PROTO_SRC" "$MEM_PROTO" && echo igual || echo difere) -- use --sync-protocol para alinhar"
  else
    python3 - "$PROTO_SRC" "$MEM_PROTO" <<'PY'
import pathlib, re, sys

src, dst = map(pathlib.Path, sys.argv[1:3])
body = src.read_text(encoding="utf-8")
body = re.sub(r"\A---\n.*?\n---\n", "", body, count=1, flags=re.S)
front = (
    "---\n"
    "name: qoder-main-orquestrador\n"
    "description: O Qoder principal planeja e delega em paralelo aos workers da malha - nunca executa artefato inline\n"
    "metadata:\n"
    "  type: feedback\n"
    "---\n\n"
    "Protocolo do Orquestrador Master da Malha (fonte unica: `rules/ORQUESTRADOR.md` do plugin\n"
    "mesh-orchestrator-plugin). Este arquivo e injetado verbatim em toda sessao deste host pelo hook\n"
    "SessionStart `~/.qoder/hooks/orquestrador-session-start.py`; para mudar o protocolo em todo lugar,\n"
    "edite o arquivo do repo e rode `install-session-protocol.sh --sync-protocol` (ou `--on <host>`).\n"
)
dst.parent.mkdir(parents=True, exist_ok=True)
dst.write_text(front + "\n" + body.lstrip("\n"), encoding="utf-8")
print("protocolo sincronizado (repo -> local): %s" % dst)
PY
  fi
  mkdir -p "$(dirname "$CACHE_PROTO")"
  cp "$PROTO_SRC" "$CACHE_PROTO"
  echo "cache do protocolo: $CACHE_PROTO"
fi

if [ "$FETCH" = 1 ]; then
  if python3 - <<'PY'
import os, pathlib, sys, urllib.request
url = os.environ.get("MESH_PROTO_URL",
    "https://raw.githubusercontent.com/victorHZDias/mesh-orchestrator-plugin/main/rules/ORQUESTRADOR.md")
try:
    data = urllib.request.urlopen(url, timeout=8).read().decode("utf-8", "replace")
except Exception as e:
    print("fetch falhou:", e); sys.exit(1)
dst = pathlib.Path.home() / ".qoder/hooks/orquestrador-protocolo.md"
dst.parent.mkdir(parents=True, exist_ok=True)
dst.write_text(data, encoding="utf-8")
print("cache atualizado do GitHub:", len(data), "bytes")
PY
  then :; else echo "aviso: segui com o protocolo local"; fi
fi

python3 - "$SETTINGS" "$HOOK_DST" <<'PY'
import datetime, json, os, pathlib, shutil, sys

settings_path, hook_path = sys.argv[1], sys.argv[2]
p = pathlib.Path(settings_path)
data = {}
if p.is_file():
    data = json.loads(p.read_text(encoding="utf-8") or "{}")

hooks = data.setdefault("hooks", {})
start = hooks.setdefault("SessionStart", [])
cmd = "python3 %s" % hook_path


def find():
    for group in start:
        for h in group.get("hooks", []):
            if h.get("name") == "orquestrador-protocolo" or h.get("command") == cmd:
                return group, h
    return None, None


group, entry = find()
if entry is not None:
    changed = False
    if entry.get("command") != cmd:
        entry["command"] = cmd
        changed = True
    if group is not None and group.get("async") is not False:
        group["async"] = False
        changed = True
    print("ja registrado em %s%s" % (p, " (comando realinhado)" if changed else ""))
else:
    backup = p.with_name(p.name + ".bak-" + datetime.datetime.now().strftime("%Y%m%d%H%M%S"))
    if p.is_file():
        shutil.copy2(p, backup)
        print("backup: %s" % backup)
    start.append({"async": False, "hooks": [
        {"type": "command", "command": cmd, "name": "orquestrador-protocolo", "timeout": 5}
    ]})
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(p)
    print("registrado hooks.SessionStart em %s" % p)
PY

echo "--- verificacao ---"
printf '%s' '{"session_id":"verify","source":"install"}' | python3 "$HOOK_DST" \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); c=d.get("hookSpecificOutput",{}).get("additionalContext",""); print("additionalContext:", len(c), "bytes;", "OK" if len(c)>200 else "VAZIO"); print(c.splitlines()[0] if c else "")'
tail -1 "$QODER_DIR/logs/orquestrador-hook.log" 2>/dev/null || true
echo "Pronto. Vale para toda sessao nova deste host (SSE/remote-control incluso)."
