#!/usr/bin/env python3
"""SessionStart hook: injeta o protocolo do Orquestrador da Malha em toda sessao.

Resolucao da fonte (primeira que existir ganha):
  1. $MESH_PROTO_FILE
  2. ~/.qoder/memory/feedback-qoder-main-orquestrador.md  (edicao viva no PC do Victor)
  3. ~/.qoder/hooks/orquestrador-protocolo.md             (cache / copia do instalador)
  4. fetch unico no GitHub (rules/ORQUESTRADOR.md) -> grava em 3
Definicoes: $MESH_PROTO_URL, $MESH_PROTO_FETCH=0 desliga o fetch de rede.
"""

import datetime
import json
import os
import pathlib
import sys
import urllib.request

RAW_URL = os.environ.get(
    "MESH_PROTO_URL",
    "https://raw.githubusercontent.com/victorHZDias/mesh-orchestrator-plugin/main/rules/ORQUESTRADOR.md",
)
QODER_DIR = pathlib.Path(os.environ.get("QODER_HOME") or (pathlib.Path.home() / ".qoder")).expanduser()
MEMORY = QODER_DIR / "memory/feedback-qoder-main-orquestrador.md"
CACHE = QODER_DIR / "hooks/orquestrador-protocolo.md"
LOG = QODER_DIR / "logs/orquestrador-hook.log"


def from_url():
    if os.environ.get("MESH_PROTO_FETCH", "1") == "0":
        return None
    try:
        with urllib.request.urlopen(RAW_URL, timeout=2.5) as resp:
            text = resp.read().decode("utf-8", "replace")
    except Exception:
        return None
    if len(text.strip()) < 200:
        return None
    try:
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(text, encoding="utf-8")
    except Exception:
        pass
    return text


def resolve():
    override = os.environ.get("MESH_PROTO_FILE")
    if override:
        p = pathlib.Path(override).expanduser()
        if p.is_file():
            return p.read_text(encoding="utf-8"), str(p)
    for path in (MEMORY, CACHE):
        if path.is_file():
            text = path.read_text(encoding="utf-8")
            if len(text.strip()) >= 200:
                return text, str(path)
    text = from_url()
    if text:
        return text, "github"
    return "", "NONE"


def main():
    try:
        event = json.load(sys.stdin)
    except Exception:
        event = {}
    text, origin = resolve()
    sid = str(event.get("session_id") or "")
    if sid:
        try:
            (QODER_DIR / "hooks").mkdir(parents=True, exist_ok=True)
            (QODER_DIR / "hooks/ultima-sessao.txt").write_text(sid + "\n", encoding="utf-8")
        except Exception:
            pass
    LOG.parent.mkdir(parents=True, exist_ok=True)
    try:
        with LOG.open("a", encoding="utf-8") as fh:
            fh.write(
                "%s\t%s\t%s\t%d\t%s\n"
                % (
                    datetime.datetime.now().isoformat(timespec="seconds"),
                    event.get("session_id", "?"),
                    event.get("source", "?"),
                    len(text),
                    origin,
                )
            )
    except Exception:
        pass
    if not text:
        print("{}")
        return
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "SessionStart",
                    "additionalContext": text,
                }
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
