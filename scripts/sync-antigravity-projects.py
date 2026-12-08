#!/usr/bin/env python3
"""Sincroniza projetos canonicos do catalogo para ~/.gemini/config/projects/ sem alterar os existentes."""

from __future__ import annotations

import json
import sys
import urllib.parse
import uuid
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CATALOG_PATH = REPO_ROOT / "skills" / "mesh-orchestrator" / "references" / "projects-catalog.json"
PROJECTS_DIR = Path.home() / ".gemini" / "config" / "projects"

GROUP_PREFIX = {
    "Pessoal": "[Pessoal]",
    "IG Educação": "[IG]",
    "Podium Educação": "[Podium]",
}


def folder_uri_for(abs_path: Path) -> str:
    return "file://" + urllib.parse.quote(str(abs_path), safe="/")


def load_existing_uris(projects_dir: Path) -> tuple[set[str], set[str]]:
    uris: set[str] = set()
    names: set[str] = set()
    if not projects_dir.is_dir():
        return uris, names
    for fp in projects_dir.glob("*.json"):
        try:
            data = json.loads(fp.read_text(encoding="utf-8"))
        except Exception:
            continue
        name = str(data.get("name") or "").strip()
        if name:
            names.add(name)
        resources = (data.get("projectResources") or {}).get("resources") or []
        for res in resources:
            uri = ((res or {}).get("gitFolder") or {}).get("folderUri")
            if uri:
                uris.add(str(uri).rstrip("/"))
                try:
                    parsed = urllib.parse.urlparse(str(uri))
                    if parsed.scheme == "file":
                        uris.add(str(Path(urllib.parse.unquote(parsed.path)).resolve()))
                except Exception:
                    pass
    return uris, names


def main() -> int:
    if not CATALOG_PATH.is_file():
        print(f"Catalogo nao encontrado: {CATALOG_PATH}", file=sys.stderr)
        return 1

    catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
    existing_uris, existing_names = load_existing_uris(PROJECTS_DIR)

    created = 0
    skipped_existing = 0
    skipped_missing_dir = 0

    for item in catalog.get("projects", []):
        raw_path = str(item.get("caminho_local") or "").strip()
        if not raw_path:
            skipped_missing_dir += 1
            continue
        abs_path = Path(raw_path).expanduser().resolve()
        if not abs_path.is_dir():
            skipped_missing_dir += 1
            continue

        uri = folder_uri_for(abs_path)
        if uri.rstrip("/") in existing_uris or str(abs_path) in existing_uris:
            skipped_existing += 1
            continue

        grupo = str(item.get("grupo") or "Pessoal")
        prefix = GROUP_PREFIX.get(grupo, f"[{grupo}]")
        display_name = f"{prefix} {item.get('nome') or item.get('id')}"
        if display_name in existing_names:
            display_name = f"{display_name} ({item.get('id')})"

        proj_uuid = str(uuid.uuid5(uuid.NAMESPACE_URL, f"antigravity-project:{abs_path}"))
        out_path = PROJECTS_DIR / f"{proj_uuid}.json"
        if out_path.exists():
            skipped_existing += 1
            continue

        payload = {
            "id": proj_uuid,
            "name": display_name,
            "projectResources": {
                "resources": [
                    {
                        "gitFolder": {
                            "folderUri": uri,
                            "defaultBranch": str(item.get("tronco") or "main"),
                        }
                    }
                ]
            },
            "permissionGrants": {
                "v2Migrated": True,
            },
            "settings": {},
            "isWorkspaceOnly": False,
        }
        out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        existing_uris.add(uri.rstrip("/"))
        existing_uris.add(str(abs_path))
        existing_names.add(display_name)
        created += 1

    print(
        json.dumps(
            {
                "created": created,
                "skipped_existing": skipped_existing,
                "skipped_missing_dir": skipped_missing_dir,
                "total_files": len(list(PROJECTS_DIR.glob("*.json"))),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
