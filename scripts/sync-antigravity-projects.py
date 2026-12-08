#!/usr/bin/env python3
"""Sincroniza a lista curada de projetos do dia a dia em ~/.gemini/config/projects/."""

from __future__ import annotations

import argparse
import json
import sys
import urllib.parse
import uuid
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE_PROJECTS_PATH = (
    REPO_ROOT / "skills" / "mesh-orchestrator" / "references" / "workspace-projects.json"
)
PROJECTS_DIR = Path.home() / ".gemini" / "config" / "projects"
MANAGED_PREFIXES = ("[IG]", "[Pessoal]", "[Podium]", "[Malha]", "[Fork]")
PROTECTED_FILES = {"default-cli-project.json"}


def folder_uri_for(abs_path: Path) -> str:
    """Retorna file:// URI percent-encoded para um caminho absoluto."""
    return "file://" + urllib.parse.quote(str(abs_path), safe="/")


def is_managed_entry(file_path: Path, data: dict) -> bool:
    """Identifica entradas gerenciadas por este script sem tocar em sidecars/sistema."""
    if file_path.name in PROTECTED_FILES or data.get("sidecar"):
        return False
    name = str(data.get("name") or "").strip()
    if name == "swarm/swarm_board" or name == "CLI Project":
        return False
    return name.startswith(MANAGED_PREFIXES)


def build_git_folder(abs_path: Path, default_branch: str | None) -> dict:
    """Monta bloco gitFolder omitindo defaultBranch quando nao ha repositorio git."""
    entry: dict[str, object] = {
        "folderUri": folder_uri_for(abs_path),
        "allowWrite": True,
    }
    if default_branch and (abs_path / ".git").exists():
        entry["defaultBranch"] = default_branch
    return {"gitFolder": entry}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sincroniza workspace-projects.json no Antigravity.")
    parser.add_argument(
        "--prune",
        action="store_true",
        help="Remove entradas gerenciadas ([IG]/[Pessoal]/[Podium]/[Malha]/[Fork]) fora da lista curada.",
    )
    args = parser.parse_args(argv)

    if not WORKSPACE_PROJECTS_PATH.is_file():
        print(f"Lista curada nao encontrada: {WORKSPACE_PROJECTS_PATH}", file=sys.stderr)
        return 1

    config = json.loads(WORKSPACE_PROJECTS_PATH.read_text(encoding="utf-8"))
    PROJECTS_DIR.mkdir(parents=True, exist_ok=True)

    written = 0
    pruned = 0
    skipped_missing: list[str] = []
    expected_ids: set[str] = set()
    expected_names: set[str] = set()

    for item in config.get("projects", []):
        name = str(item.get("name") or "").strip()
        raw_paths = [str(p).strip() for p in (item.get("paths") or []) if str(p).strip()]
        if not name or not raw_paths:
            continue

        resolved_paths: list[Path] = []
        missing_for_item: list[str] = []
        for raw_p in raw_paths:
            candidate = Path(raw_p).expanduser()
            if candidate.is_dir():
                resolved_paths.append(candidate.resolve())
            else:
                missing_for_item.append(raw_p)

        if missing_for_item and not resolved_paths:
            skipped_missing.extend(missing_for_item)
            continue
        if missing_for_item:
            skipped_missing.extend(missing_for_item)

        primary_path = resolved_paths[0]
        proj_uuid = str(uuid.uuid5(uuid.NAMESPACE_URL, f"antigravity-project:{primary_path}"))
        out_path = PROJECTS_DIR / f"{proj_uuid}.json"
        default_branch = item.get("defaultBranch")
        branch_str = str(default_branch).strip() if default_branch else None

        payload = {
            "id": proj_uuid,
            "name": name,
            "projectResources": {
                "resources": [build_git_folder(p, branch_str) for p in resolved_paths]
            },
            "permissionGrants": {
                "v2Migrated": True,
            },
            "settings": {},
            "isWorkspaceOnly": False,
        }
        out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        expected_ids.add(proj_uuid)
        expected_names.add(name)
        written += 1

    if args.prune:
        for fp in sorted(PROJECTS_DIR.glob("*.json")):
            try:
                data = json.loads(fp.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not is_managed_entry(fp, data):
                continue
            entry_id = str(data.get("id") or fp.stem)
            entry_name = str(data.get("name") or "").strip()
            if entry_id not in expected_ids or entry_name not in expected_names:
                fp.unlink()
                pruned += 1

    print(
        json.dumps(
            {
                "written": written,
                "pruned": pruned,
                "skipped_missing": skipped_missing,
                "total_files": len(list(PROJECTS_DIR.glob("*.json"))),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
