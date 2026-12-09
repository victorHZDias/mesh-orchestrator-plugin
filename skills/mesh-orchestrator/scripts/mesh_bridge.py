#!/usr/bin/env python3
"""Ponte unificada entre o Antigravity (local ou nuvem) e a malha Mesh.

Suporta dois transportes transparentes:
1. HTTPS direto contra MESH_TASKAPI_URL (padrao https://taskapi.vzdapplication.com)
   quando MESH_TASKAPI_TOKEN estiver definido no ambiente (ideal para sessoes na nuvem).
2. CLI local `meshctl` (padrao no PC, abrindo tunel SSH efemero automaticamente).

Recursos principais:
- Diagnostico de saude (workers vivos por no, provedores ativos, fila recente).
- Resolucao topologica de DAG com referencias locais ($1, $step_id) e deteccao de ciclos.
- Rodizio inteligente de provedores por tier (zero/cheap/balanced/deep/auto) para
  economizar cotas (shell -> opencode -> zcode -> qoder -> gemini -> agyclaude).
- Espacamento automatico (--after) para evitar rajadas 429 no mesmo provedor.
- Fallback automatico em caso de HTTP 503 de provedor/no indisponivel.
- Modo --dry-run para validar DAG e distribuicao sem criar tarefas reais.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

DEFAULT_TASKAPI_URL = "https://taskapi.vzdapplication.com"
DEFAULT_ORIGIN_CHAT_LOCAL = "painel:antigravity"
DEFAULT_ORIGIN_CHAT_CLOUD = "painel:antigravity-cloud"
FALLBACK_ASSIGNEE_LOCAL = "local"

KNOWN_PROVIDERS = ["opencode", "zcode", "qoder", "gemini", "agyclaude", "claude", "codex"]

TIER_POOLS: dict[str, list[str]] = {
    "cheap": ["opencode", "qoder"],
    "balanced": ["qoder", "opencode"],
    "deep": ["qoder", "opencode", "gemini", "agyclaude"],
}

PROVIDER_PARALLEL_SOFT_CAP: dict[str, int] = {
    "opencode": 3,
    "qoder": 3,
    "zcode": 2,
    "gemini": 1,
    "agyclaude": 1,
    "claude": 1,
    "codex": 1,
}

TERMINAL_STATUSES = {"done", "failed", "canceled", "cancelled", "blocked", "rejected"}

SECURITY_KEYWORDS = (
    "producao",
    "produção",
    "prod",
    "deploy",
    "secret",
    "credencial",
    "token",
    "dns",
    "iam",
    "terraform",
    "kubectl",
    "rds",
    "drop ",
    "truncate ",
    "delete ",
)

KNOWN_ASSIGNEES = {
    "ivaldi",
    "sindri",
    "sleipnir",
    "bifrost",
    "urd",
    "vidar",
    "huginn",
    "valkyrja",
    "muninn",
    "tyr",
    "forseti",
    "baldr",
    "bragi",
    "kvasir",
    "dellingr",
    "vor",
    "volundr",
    "mimir",
    "shell",
    "local",
    "vps",
}


class BridgeError(RuntimeError):
    """Erro operacional da ponte Mesh."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def find_meshctl(env: dict[str, str] | None = None) -> str | None:
    """Localiza o binario/wrapper `meshctl` no PATH ou em ~/.local/bin."""
    source_env = env or os.environ
    path_hit = shutil.which("meshctl", path=source_env.get("PATH"))
    if path_hit:
        return path_hit
    home = source_env.get("HOME") or str(Path.home())
    candidate = Path(home) / ".local" / "bin" / "meshctl"
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return str(candidate)
    return None


def detect_transport(
    prefer: str = "auto", env: dict[str, str] | None = None
) -> tuple[str, str]:
    """Determina o transporte ativo ('https' ou 'meshctl') e seu endpoint/binario."""
    source_env = env or os.environ
    token = source_env.get("MESH_TASKAPI_TOKEN", "").strip()
    url = source_env.get("MESH_TASKAPI_URL", "").strip() or DEFAULT_TASKAPI_URL
    meshctl_bin = find_meshctl(source_env)

    if prefer == "https":
        if not token:
            raise BridgeError(
                "Transporte 'https' exige MESH_TASKAPI_TOKEN definido no ambiente."
            )
        return "https", url.rstrip("/")

    if prefer == "meshctl":
        if not meshctl_bin:
            raise BridgeError(
                "Transporte 'meshctl' solicitado, mas `meshctl` nao foi encontrado no PATH nem em ~/.local/bin/meshctl."
            )
        return "meshctl", meshctl_bin

    if token:
        return "https", url.rstrip("/")
    if meshctl_bin:
        return "meshctl", meshctl_bin

    raise BridgeError(
        "Nenhum transporte disponivel. Defina MESH_TASKAPI_TOKEN (para sessao na nuvem via HTTPS) "
        "ou instale `meshctl` em ~/.local/bin/meshctl (para sessao local no PC)."
    )


def infer_provider_from_instance(instance: str) -> str | None:
    """Infere o provedor provavel a partir do nome da instancia de worker local."""
    low = instance.lower()
    for provider in ("agyclaude", "opencode", "qoder", "zcode", "gemini", "claude", "codex"):
        if provider in low:
            return provider
    return None


def is_security_sensitive(task: dict[str, Any]) -> bool:
    """Detecta se a tarefa toca seguranca/producao e nao deve ir para opencode."""
    if str(task.get("assignee", "")).strip().lower() in {"vidar", "valkyrja"}:
        return True
    haystack = " ".join(
        str(task.get(k, "") or "") for k in ("title", "body", "verify", "target")
    ).lower()
    return any(kw in haystack for kw in SECURITY_KEYWORDS)


class MeshClient:
    """Cliente abstrato para Task API via HTTPS direto ou `meshctl`."""

    def __init__(
        self,
        mode: str,
        target: str,
        token: str = "",
        origin_chat: str = "",
        runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    ) -> None:
        self.mode = mode
        self.target = target
        self.token = token
        self.origin_chat = origin_chat or (
            DEFAULT_ORIGIN_CHAT_CLOUD if mode == "https" else DEFAULT_ORIGIN_CHAT_LOCAL
        )
        self._runner = runner or subprocess.run

    @classmethod
    def from_env(
        cls, prefer: str = "auto", env: dict[str, str] | None = None
    ) -> "MeshClient":
        source_env = dict(env or os.environ)
        mode, target = detect_transport(prefer=prefer, env=source_env)
        token = source_env.get("MESH_TASKAPI_TOKEN", "").strip()
        origin = source_env.get("MESH_ORIGIN_CHAT", "").strip()
        return cls(mode=mode, target=target, token=token, origin_chat=origin)

    def _http_json(
        self, method: str, path: str, payload: dict[str, Any] | None = None
    ) -> Any:
        url = f"{self.target}{path}"
        data = None
        headers = {
            "Accept": "application/json",
            "User-Agent": "mesh-orchestrator-bridge/1.0",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"

        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read().decode("utf-8").strip()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace").strip()
            msg = body
            try:
                parsed = json.loads(body)
                if isinstance(parsed, dict) and parsed.get("error"):
                    msg = str(parsed["error"])
            except json.JSONDecodeError:
                pass
            raise BridgeError(
                f"HTTP {exc.code} em {method} {path}: {msg}", status_code=exc.code
            ) from exc
        except urllib.error.URLError as exc:
            raise BridgeError(f"Erro de rede em {method} {path}: {exc.reason}") from exc

    def _run_meshctl(
        self, args: list[str], extra_env: dict[str, str] | None = None
    ) -> str:
        env = os.environ.copy()
        env.setdefault("MESH_ORIGIN_CHAT", self.origin_chat)
        if extra_env:
            env.update(extra_env)
        proc = self._runner(
            [self.target, *args],
            capture_output=True,
            text=True,
            env=env,
            timeout=65,
        )
        if proc.returncode != 0:
            err_txt = (proc.stderr or proc.stdout or "").strip()
            status = 503 if "503" in err_txt or "nao ha worker vivo" in err_txt else None
            raise BridgeError(
                f"`meshctl {' '.join(args[:2])}` falhou (exit {proc.returncode}): {err_txt}",
                status_code=status,
            )
        return proc.stdout.strip()

    def list_agents(self) -> list[dict[str, Any]]:
        if self.mode == "https":
            res = self._http_json("GET", "/agents")
            return res if isinstance(res, list) else []
        out = self._run_meshctl(["agents"])
        parsed = json.loads(out) if out else []
        return parsed if isinstance(parsed, list) else []

    def list_alive_backends(self, agents: list[dict[str, Any]] | None = None) -> list[str]:
        if self.mode == "https":
            try:
                res = self._http_json("GET", "/backends")
                if isinstance(res, dict) and isinstance(res.get("vivos"), list):
                    return [str(b) for b in res["vivos"] if b]
            except BridgeError:
                pass

        agent_list = agents if agents is not None else self.list_agents()
        inferred: list[str] = []
        for ag in agent_list:
            if not ag.get("alive", True):
                continue
            prov = infer_provider_from_instance(str(ag.get("instance", "")))
            if prov and prov not in inferred:
                inferred.append(prov)
        # Se houver nos VPS com IDs hexadecimais sem nome de motor, manter fallback padrao
        has_opaque_alive = any(
            ag.get("alive", True)
            and infer_provider_from_instance(str(ag.get("instance", ""))) is None
            for ag in agent_list
        )
        if has_opaque_alive or not inferred:
            fallback_list = (
                ("opencode", "qoder", "zcode", "gemini", "agyclaude")
                if os.environ.get("MESH_ENABLE_ZCODE") == "1"
                else ("opencode", "qoder", "gemini", "agyclaude")
            )
            for p in fallback_list:
                if p not in inferred:
                    inferred.append(p)
        return inferred

    def list_tasks(self, status: str = "", limit: int = 20) -> list[dict[str, Any]]:
        if self.mode == "https":
            qs = {"limit": str(limit)}
            if status:
                qs["status"] = status
            res = self._http_json("GET", f"/tasks?{urllib.parse.urlencode(qs)}")
            return res if isinstance(res, list) else []
        args = ["tasks", "--limit", str(limit)]
        if status:
            args.extend(["--status", status])
        out = self._run_meshctl(args)
        parsed = json.loads(out) if out else []
        return parsed if isinstance(parsed, list) else []

    def get_task(self, task_id: str) -> dict[str, Any]:
        if self.mode == "https":
            res = self._http_json("GET", f"/tasks/{urllib.parse.quote(task_id)}")
            return res if isinstance(res, dict) else {}
        out = self._run_meshctl(["task", task_id])
        parsed = json.loads(out) if out else {}
        return parsed if isinstance(parsed, dict) else {}

    def list_projects(self) -> list[dict[str, Any]]:
        if self.mode == "meshctl":
            out = self._run_meshctl(["projects"])
            parsed = json.loads(out) if out else []
            return parsed if isinstance(parsed, list) else []

        heimdall_url = os.environ.get("HEIMDALL_URL", "").strip().rstrip("/")
        if heimdall_url:
            req = urllib.request.Request(f"{heimdall_url}/projects", method="GET")
            try:
                with urllib.request.urlopen(req, timeout=15) as resp:
                    parsed = json.loads(resp.read().decode("utf-8"))
                    if isinstance(parsed, list):
                        return parsed
            except Exception:
                pass

        # Fallback em sessao na nuvem: extrai project_id das tarefas recentes
        tasks = self.list_tasks(limit=100)
        seen: dict[str, dict[str, Any]] = {}
        for t in tasks:
            pid = str(t.get("project_id") or "").strip()
            if pid and pid not in seen:
                seen[pid] = {
                    "id": pid,
                    "nome": pid,
                    "origem": "inferido-de-tasks-recentes",
                }
        return list(seen.values())

    def search_memory(
        self, query: str, limit: int = 5, tipo: str = ""
    ) -> list[dict[str, Any]] | dict[str, Any]:
        if self.mode == "https":
            payload: dict[str, Any] = {"consulta": query, "limite": limit}
            if tipo:
                payload["tipos"] = [tipo]
            return self._http_json("POST", "/memorias/buscar", payload)
        args = ["memoria", "buscar", query, "--limite", str(limit)]
        if tipo:
            args.extend(["--tipo", tipo])
        out = self._run_meshctl(args)
        return json.loads(out) if out else []

    def control_tasks(self, action: str, task_ids: list[str]) -> list[dict[str, Any]]:
        if action not in {"cancel", "pause", "resume"}:
            raise BridgeError(f"Acao invalida: {action}")
        results: list[dict[str, Any]] = []
        if self.mode == "https":
            for tid in task_ids:
                res = self._http_json(
                    "POST", f"/tasks/{urllib.parse.quote(tid)}/{action}", {}
                )
                results.append({"id": tid, "action": action, "response": res})
            return results
        out = self._run_meshctl([action, *task_ids])
        return [{"ids": task_ids, "action": action, "output": out}]

    def create_task(self, spec: dict[str, Any]) -> dict[str, Any]:
        """Cria uma tarefa unica via HTTPS ou `meshctl delegate`."""
        assignee = str(spec.get("assignee") or "").strip()
        title = str(spec.get("title") or "").strip()
        body = str(spec.get("body") or "").strip()
        verify = str(spec.get("verify") or "").strip()
        node = str(spec.get("node") or "").strip()
        backend = str(spec.get("backend") or "").strip()
        zero_tier = str(spec.get("tier") or "").strip().lower() == "zero"
        project = str(spec.get("project_id") or spec.get("project") or "").strip()
        pedido = str(spec.get("pedido_id") or spec.get("pedido") or "").strip()
        parent = str(spec.get("parent") or "").strip()
        priority = str(spec.get("priority") or "").strip()
        after = str(spec.get("after") or spec.get("scheduled_at") or "").strip()
        is_design = bool(spec.get("design") or spec.get("exige_open_design"))
        depends_on = [str(x) for x in (spec.get("depends_on") or []) if x]
        depends_on_failure = [
            str(x) for x in (spec.get("depends_on_failure") or []) if x
        ]
        criterios = [str(x) for x in (spec.get("criterios") or []) if x]

        if not assignee or not title:
            raise BridgeError("Cada tarefa exige `assignee` e `title`.")

        if self.mode == "https":
            payload: dict[str, Any] = {
                "assignee": assignee,
                "title": title,
                "body": body,
                "chat_id": self.origin_chat,
            }
            if verify and not zero_tier:
                payload["verify"] = verify
            if node:
                payload["node"] = node
            if backend and not zero_tier:
                payload["backend"] = backend
                payload["backend_sugerido"] = backend
            if project:
                payload["project_id"] = project
            if pedido:
                payload["pedido_id"] = pedido
            if parent:
                payload["parent"] = parent
            if priority:
                payload["priority"] = priority
            if after:
                payload["scheduled_at"] = after
            if is_design:
                payload["exige_open_design"] = True
            if depends_on:
                payload["depends_on"] = depends_on
            if depends_on_failure:
                payload["depends_on_failure"] = depends_on_failure
            if criterios:
                payload["criterios"] = criterios

            res = self._http_json("POST", "/tasks", payload)
            return {
                "id": str(res.get("id", "")),
                "backend": str(res.get("backend") or backend),
                "backend_fixo": bool(res.get("backend_fixo")),
                "raw": res,
            }

        args = ["delegate", "--assignee", assignee, "--title", title]
        if body:
            args.extend(["--body", body])
        if verify and not zero_tier:
            args.extend(["--verify", verify])
        if node:
            args.extend(["--node", node])
        if backend and not zero_tier:
            args.extend(["--backend", backend])
        if project:
            args.extend(["--project", project])
        if pedido:
            args.extend(["--pedido", pedido])
        if parent:
            args.extend(["--parent", parent])
        if priority:
            args.extend(["--priority", priority])
        if after:
            args.extend(["--after", after])
        if is_design:
            args.append("--design")
        if depends_on:
            args.extend(["--depends-on", ",".join(depends_on)])
        if depends_on_failure:
            args.extend(["--depends-on-failure", ",".join(depends_on_failure)])
        if criterios:
            args.extend(["--criterios", ";".join(criterios)])

        extra_env: dict[str, str] = {"MESH_ORIGIN_CHAT": self.origin_chat}
        if backend and not zero_tier:
            # No meshctl, MESH_MOTOR_PEDIDO e o campo que fixa o backend no taskapi.
            extra_env["MESH_MOTOR_PEDIDO"] = backend

        out = self._run_meshctl(args, extra_env=extra_env)
        match = re.search(r"tarefa criada:\s*(\S+)", out)
        if not match:
            raise BridgeError(f"Nao foi possivel extrair task_id da saida: {out}")
        return {
            "id": match.group(1),
            "backend": backend or "auto",
            "backend_fixo": bool(backend and not zero_tier),
            "raw": out,
        }


def normalize_batch_tasks(raw_data: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Normaliza entrada JSON (lista ou objeto {project, pedido, tasks})."""
    meta: dict[str, Any] = {}
    if isinstance(raw_data, list):
        tasks = list(raw_data)
    elif isinstance(raw_data, dict) and isinstance(raw_data.get("tasks"), list):
        meta = {k: v for k, v in raw_data.items() if k != "tasks"}
        tasks = list(raw_data["tasks"])
    else:
        raise BridgeError("JSON deve ser uma lista de tarefas ou um objeto com chave `tasks`.")

    if not tasks:
        raise BridgeError("Nenhuma tarefa encontrada no lote.")

    normalized: list[dict[str, Any]] = []
    seen_steps: set[str] = set()
    for idx, item in enumerate(tasks, start=1):
        if not isinstance(item, dict):
            raise BridgeError(f"Tarefa #{idx} deve ser um objeto JSON.")
        t = dict(item)
        step_id = str(t.get("step_id") or t.get("id") or idx)
        if step_id in seen_steps:
            raise BridgeError(f"step_id duplicado no lote: {step_id!r}")
        seen_steps.add(step_id)
        t["step_id"] = step_id
        if not t.get("project") and not t.get("project_id") and meta.get("project"):
            t["project"] = meta["project"]
        if not t.get("pedido") and not t.get("pedido_id") and meta.get("pedido"):
            t["pedido"] = meta["pedido"]
        normalized.append(t)

    return meta, normalized


def extract_local_refs(deps: list[Any] | None) -> list[str]:
    """Extrai referencias locais ($step_id) de uma lista de dependencias."""
    refs: list[str] = []
    for dep in deps or []:
        s = str(dep).strip()
        if s.startswith("$"):
            refs.append(s[1:])
    return refs


def topological_sort_tasks(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Ordena tarefas em ordem topologica validando referencias e ausencia de ciclos."""
    by_step = {t["step_id"]: t for t in tasks}
    in_degree: dict[str, int] = {t["step_id"]: 0 for t in tasks}
    children: dict[str, list[str]] = defaultdict(list)

    for t in tasks:
        sid = t["step_id"]
        all_refs = extract_local_refs(t.get("depends_on")) + extract_local_refs(
            t.get("depends_on_failure")
        )
        unique_refs: list[str] = []
        for ref in all_refs:
            if ref == sid:
                raise BridgeError(f"Auto-dependencia invalida na tarefa {sid!r}.")
            if ref not in by_step:
                raise BridgeError(
                    f"Dependencia local '${ref}' referenciada pela tarefa {sid!r} nao existe no lote."
                )
            if ref not in unique_refs:
                unique_refs.append(ref)
        for ref in unique_refs:
            children[ref].append(sid)
            in_degree[sid] += 1

    # Preserva a ordem original entre nos prontos
    order_index = {t["step_id"]: i for i, t in enumerate(tasks)}
    ready = sorted(
        [sid for sid, deg in in_degree.items() if deg == 0],
        key=lambda sid: order_index[sid],
    )
    ordered: list[dict[str, Any]] = []

    while ready:
        cur = ready.pop(0)
        ordered.append(by_step[cur])
        for child in children[cur]:
            in_degree[child] -= 1
            if in_degree[child] == 0:
                ready.append(child)
        ready.sort(key=lambda sid: order_index[sid])

    if len(ordered) != len(tasks):
        cyclic = [sid for sid, deg in in_degree.items() if deg > 0]
        raise BridgeError(f"Ciclo detectado no DAG entre as tarefas: {', '.join(cyclic)}")

    return ordered


def assign_providers_and_stagger(
    ordered_tasks: list[dict[str, Any]],
    alive_backends: list[str],
    stagger: bool = True,
    stagger_step_seconds: int = 60,
) -> list[dict[str, Any]]:
    """Atribui provedores (rodizio por tier) e espacamento --after para evitar 429."""
    alive_set = [b for b in alive_backends if b]
    usage_count: Counter[str] = Counter()
    wave_provider_count: Counter[str] = Counter()
    planned: list[dict[str, Any]] = []

    for task in ordered_tasks:
        spec = dict(task)
        assignee = str(spec.get("assignee") or "").strip().lower()
        tier = str(spec.get("tier") or "balanced").strip().lower()
        explicit_backend = str(spec.get("backend") or "").strip().lower()

        if assignee == "shell" or tier == "zero":
            spec["assignee"] = (
                assignee if assignee and assignee != "shell" else FALLBACK_ASSIGNEE_LOCAL
            )
            spec["tier"] = "zero"
            spec["backend"] = ""
            spec["candidate_backends"] = []
            planned.append(spec)
            continue

        if explicit_backend:
            chosen = explicit_backend
            pool = [chosen]
        elif tier == "auto":
            chosen = ""
            pool = []
        else:
            enable_zcode = os.environ.get("MESH_ENABLE_ZCODE") == "1"
            security_sensitive = is_security_sensitive(spec)
            if security_sensitive:
                base_pool = ["qoder", "gemini", "agyclaude"]
            else:
                base_pool = list(TIER_POOLS.get(tier, TIER_POOLS["balanced"]))
            if enable_zcode and "zcode" not in base_pool:
                if "qoder" in base_pool:
                    base_pool.insert(base_pool.index("qoder") + 1, "zcode")
                else:
                    base_pool.append("zcode")
            pool = [p for p in base_pool if p in alive_set] if alive_set else list(base_pool)
            if not pool:
                fallback_order = ["qoder", "opencode", "gemini", "agyclaude"]
                pool = [
                    p
                    for p in fallback_order
                    if p in alive_set and not (security_sensitive and p == "opencode")
                ]
            if not pool:
                pool = list(base_pool)
            # Seleciona o provedor menos usado no lote, mantendo a prioridade do tier no empate
            chosen = min(pool, key=lambda p: (usage_count[p], pool.index(p)))

        if chosen:
            usage_count[chosen] += 1
            spec["backend"] = chosen
            spec["candidate_backends"] = [chosen] + [p for p in pool if p != chosen]
        else:
            spec["backend"] = ""
            spec["candidate_backends"] = []

        # Espacamento apenas para tarefas raiz (sem dependencias) que excedem capacidade paralela
        has_deps = bool(spec.get("depends_on") or spec.get("depends_on_failure"))
        if stagger and chosen and not has_deps and not spec.get("after"):
            wave_idx = wave_provider_count[chosen]
            wave_provider_count[chosen] += 1
            soft_cap = PROVIDER_PARALLEL_SOFT_CAP.get(chosen, 2)
            if wave_idx >= soft_cap:
                delay = (wave_idx - soft_cap + 1) * stagger_step_seconds
                spec["after"] = f"{delay}s"

        planned.append(spec)

    return planned


def resolve_dependency_ids(
    deps: list[Any] | None, id_map: dict[str, str]
) -> list[str]:
    """Substitui referencias locais $step_id pelos IDs reais ja criados."""
    resolved: list[str] = []
    for dep in deps or []:
        s = str(dep).strip()
        if not s:
            continue
        if s.startswith("$"):
            ref = s[1:]
            if ref not in id_map:
                raise BridgeError(f"Dependencia '${ref}' nao foi criada antes da tarefa dependente.")
            resolved.append(id_map[ref])
        else:
            resolved.append(s)
    return resolved


def dispatch_batch(
    client: MeshClient,
    tasks: list[dict[str, Any]],
    dry_run: bool = False,
    stagger: bool = True,
) -> dict[str, Any]:
    """Planeja e despacha um lote DAG completo com rodizio e fallback em 503."""
    ordered = topological_sort_tasks(tasks)
    alive_backends = client.list_alive_backends()
    planned = assign_providers_and_stagger(
        ordered, alive_backends=alive_backends, stagger=stagger
    )

    if dry_run:
        return {
            "dry_run": True,
            "transport": client.mode,
            "alive_backends": alive_backends,
            "planned": [
                {
                    "step_id": t["step_id"],
                    "title": t["title"],
                    "assignee": t["assignee"],
                    "tier": t.get("tier", "balanced"),
                    "backend": t.get("backend") or "auto",
                    "node": t.get("node") or "auto",
                    "after": t.get("after") or "",
                    "depends_on": t.get("depends_on") or [],
                    "depends_on_failure": t.get("depends_on_failure") or [],
                }
                for t in planned
            ],
        }

    id_map: dict[str, str] = {}
    created: list[dict[str, Any]] = []

    for spec in planned:
        concrete = dict(spec)
        concrete["depends_on"] = resolve_dependency_ids(spec.get("depends_on"), id_map)
        concrete["depends_on_failure"] = resolve_dependency_ids(
            spec.get("depends_on_failure"), id_map
        )

        candidates = list(spec.get("candidate_backends") or [])
        if not candidates:
            candidates = [spec.get("backend", "")]

        last_err: BridgeError | None = None
        result: dict[str, Any] | None = None
        used_backend = ""

        for candidate in candidates:
            attempt_spec = dict(concrete)
            attempt_spec["backend"] = candidate
            try:
                result = client.create_task(attempt_spec)
                used_backend = result.get("backend") or candidate or "auto"
                break
            except BridgeError as exc:
                last_err = exc
                if exc.status_code == 503:
                    continue
                raise

        if result is None:
            raise last_err or BridgeError("Falha ao criar tarefa na malha.")

        id_map[spec["step_id"]] = result["id"]
        created.append(
            {
                "step_id": spec["step_id"],
                "id": result["id"],
                "title": spec["title"],
                "assignee": spec["assignee"],
                "backend": used_backend,
                "node": spec.get("node") or "auto",
                "after": spec.get("after") or "",
                "depends_on": concrete["depends_on"],
                "depends_on_failure": concrete["depends_on_failure"],
            }
        )

    return {
        "dry_run": False,
        "transport": client.mode,
        "alive_backends": alive_backends,
        "id_map": id_map,
        "created": created,
    }


def summarize_status(client: MeshClient, task_limit: int = 10) -> dict[str, Any]:
    """Coleta inventario de workers vivos por no, backends e tarefas recentes."""
    agents = client.list_agents()
    backends = client.list_alive_backends(agents=agents)
    tasks = client.list_tasks(limit=task_limit)

    by_node: dict[str, list[dict[str, Any]]] = defaultdict(list)
    alive_count = 0
    for ag in agents:
        node = str(ag.get("node") or "unknown")
        is_alive = bool(ag.get("alive"))
        if is_alive:
            alive_count += 1
        by_node[node].append(
            {
                "instance": ag.get("instance"),
                "alive": is_alive,
                "age_seconds": round(float(ag.get("age_seconds") or 0), 1),
                "provider_hint": infer_provider_from_instance(str(ag.get("instance") or "")),
            }
        )

    status_counts = Counter(str(t.get("status") or "unknown") for t in tasks)
    return {
        "transport": client.mode,
        "target": client.target,
        "workers_total": len(agents),
        "workers_alive": alive_count,
        "nodes": dict(by_node),
        "alive_backends": backends,
        "recent_tasks_counts": dict(status_counts),
        "recent_tasks": [
            {
                "id": t.get("id"),
                "status": t.get("status"),
                "assignee": t.get("assignee"),
                "node": t.get("owner_node") or t.get("node"),
                "backend": t.get("backend"),
                "modelo_usado": t.get("modelo_usado"),
                "project_id": t.get("project_id"),
                "title": t.get("title"),
            }
            for t in tasks
        ],
    }


def format_status_table(summary: dict[str, Any]) -> str:
    """Formata o status da malha em texto legivel."""
    lines = [
        f"Transporte: {summary['transport']} ({summary['target']})",
        f"Workers vivos: {summary['workers_alive']}/{summary['workers_total']}",
        f"Provedores vivos: {', '.join(summary['alive_backends'])}",
        "",
        "Nos:",
    ]
    for node, workers in sorted(summary["nodes"].items()):
        alive_n = sum(1 for w in workers if w["alive"])
        lines.append(f"  - {node}: {alive_n}/{len(workers)} vivos")
        for w in workers:
            state = "alive" if w["alive"] else "down"
            hint = f" [{w['provider_hint']}]" if w.get("provider_hint") else ""
            lines.append(
                f"      * {w['instance']}{hint} ({state}, {w['age_seconds']}s)"
            )
    lines.append("")
    lines.append(
        f"Tarefas recentes (amostra={len(summary['recent_tasks'])}): {summary['recent_tasks_counts']}"
    )
    for t in summary["recent_tasks"][:10]:
        lines.append(
            f"  - {t['id']} | {t['status']} | {t['assignee']} | {t['node'] or '-'} | "
            f"{t['modelo_usado'] or t['backend'] or '-'} | {t['title']}"
        )
    return "\n".join(lines)


def _build_watch_summary(
    task_ids: list[str],
    snapshots: dict[str, dict[str, Any]],
    timed_out: bool,
) -> dict[str, Any]:
    """Agrega contagem de status, provedores usados e IDs que nao terminaram em done."""
    status_counts: Counter[str] = Counter()
    providers_counts: Counter[str] = Counter()
    failed_ids: list[str] = []

    for tid in task_ids:
        detail = snapshots.get(tid, {})
        status = str(detail.get("status") or "unknown").lower()
        status_counts[status] += 1
        if status != "done":
            failed_ids.append(tid)

        assignee = str(detail.get("assignee") or "").strip().lower()
        provider = (
            str(detail.get("modelo_usado") or "").strip()
            or str(detail.get("backend") or "").strip()
            or (
                FALLBACK_ASSIGNEE_LOCAL
                if assignee == FALLBACK_ASSIGNEE_LOCAL
                else "unknown"
            )
        )
        providers_counts[provider] += 1

    return {
        "total": len(task_ids),
        "by_status": dict(status_counts),
        "providers_used": dict(providers_counts),
        "failed_ids": failed_ids,
        "all_done_ok": (not timed_out) and (len(failed_ids) == 0),
    }


def _start_webhook_listener(port: int, wake_event: threading.Event) -> ThreadingHTTPServer:
    """Sobe listener HTTP leve local para acordar `watch_tasks` via webhook da malha."""

    class _WakeHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length") or "0")
            if length > 0:
                self.rfile.read(min(length, 65536))
            wake_event.set()
            body = b'{"ok":true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", port), _WakeHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def _format_watch_tasks(task_ids: list[str], snapshots: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "id": tid,
            "status": snapshots.get(tid, {}).get("status", "unknown"),
            "title": snapshots.get(tid, {}).get("title"),
            "assignee": snapshots.get(tid, {}).get("assignee"),
            "node": snapshots.get(tid, {}).get("owner_node") or snapshots.get(tid, {}).get("node"),
            "worker_instance": snapshots.get(tid, {}).get("worker_instance"),
            "backend": snapshots.get(tid, {}).get("backend"),
            "modelo_usado": snapshots.get(tid, {}).get("modelo_usado"),
            "cost_usd": snapshots.get(tid, {}).get("cost_usd"),
            "result_snippet": str(snapshots.get(tid, {}).get("result") or "")[:600],
        }
        for tid in task_ids
    ]


def watch_tasks(
    client: MeshClient,
    task_ids: list[str],
    interval: int = 45,
    timeout: int = 1800,
    quiet: bool = False,
    webhook_port: int = 0,
    fail_fast: bool = False,
) -> dict[str, Any]:
    """Acompanha tarefas passivamente ate estado terminal, fail-fast ou timeout."""
    deadline = time.monotonic() + timeout
    last_states: dict[str, str] = {}
    snapshots: dict[str, dict[str, Any]] = {}
    wake_event = threading.Event()
    server = _start_webhook_listener(webhook_port, wake_event) if webhook_port > 0 else None

    try:
        while True:
            all_done = True
            has_failure = False
            for tid in task_ids:
                detail = client.get_task(tid)
                status = str(detail.get("status") or "unknown").lower()
                snapshots[tid] = detail
                if not quiet and last_states.get(tid) != status:
                    last_states[tid] = status
                    print(
                        f"[watch] {tid} -> {status} (node={detail.get('owner_node') or '-'}, "
                        f"backend={detail.get('modelo_usado') or detail.get('backend') or '-'})",
                        flush=True,
                    )
                if status not in TERMINAL_STATUSES:
                    all_done = False
                elif status != "done":
                    has_failure = True

            if all_done or (fail_fast and has_failure):
                return {
                    "timed_out": False,
                    "fail_fast_triggered": bool(fail_fast and has_failure and not all_done),
                    "summary": _build_watch_summary(task_ids, snapshots, timed_out=False),
                    "tasks": _format_watch_tasks(task_ids, snapshots),
                }

            if time.monotonic() >= deadline:
                return {
                    "timed_out": True,
                    "summary": _build_watch_summary(task_ids, snapshots, timed_out=True),
                    "tasks": _format_watch_tasks(task_ids, snapshots),
                }

            wake_event.wait(timeout=max(1, interval))
            wake_event.clear()
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Ponte de orquestracao do Antigravity para a malha Mesh (PC local e nuvem)."
    )
    parser.add_argument(
        "--transport",
        choices=["auto", "meshctl", "https"],
        default="auto",
        help="Forca o transporte (padrao: auto)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser("status", help="Mostra workers vivos, provedores e fila recente")
    p_status.add_argument("--limit", type=int, default=10)
    p_status.add_argument("--format", choices=["json", "table"], default="json")

    p_proj = sub.add_parser("projects", help="Lista projetos conhecidos")
    p_proj.add_argument("--search", default="", help="Filtra por id ou nome")

    p_disp = sub.add_parser("dispatch", help="Despacha lote JSON ou tarefa unica com rodizio de provedores")
    p_disp.add_argument("--file", help="Arquivo JSON com lote DAG")
    p_disp.add_argument("--stdin", action="store_true", help="Ler lote JSON do stdin")
    p_disp.add_argument("--dry-run", action="store_true", help="Valida e mostra plano sem criar tarefas")
    p_disp.add_argument("--no-stagger", action="store_true", help="Desativa espacamento automatico --after")
    p_disp.add_argument("--assignee", help="Especialista (para tarefa unica)")
    p_disp.add_argument("--title", help="Titulo (para tarefa unica)")
    p_disp.add_argument("--body", default="", help="Corpo/especificacao (para tarefa unica)")
    p_disp.add_argument("--verify", default="", help="Comando de verificacao (para tarefa unica)")
    p_disp.add_argument("--project", default="", help="ID do projeto")
    p_disp.add_argument("--pedido", default="", help="ID do pedido")
    p_disp.add_argument("--tier", default="balanced", choices=["zero", "cheap", "balanced", "deep", "auto"])
    p_disp.add_argument("--backend", default="", help="Forca provedor especifico")
    p_disp.add_argument("--node", default="", help="Forca no (local ou vps)")
    p_disp.add_argument("--priority", default="", help="Prioridade (alta, media, baixa)")
    p_disp.add_argument("--after", default="", help="Atraso antes de entrar na fila")
    p_disp.add_argument("--depends-on", default="", help="IDs separados por virgula")
    p_disp.add_argument("--depends-on-failure", default="", help="IDs separados por virgula")
    p_disp.add_argument("--criterios", default="", help="Criterios separados por ';'")
    p_disp.add_argument("--design", action="store_true", help="Marca tarefa de design (Open Design)")

    p_watch = sub.add_parser("watch", help="Acompanha tarefas passivamente ate conclusao")
    p_watch.add_argument("ids", nargs="+", help="IDs das tarefas")
    p_watch.add_argument("--interval", type=int, default=45)
    p_watch.add_argument("--timeout", type=int, default=1800)
    p_watch.add_argument("-q", "--quiet", action="store_true", help="Suprime logs intermediarios [watch]")
    p_watch.add_argument("--webhook-port", type=int, default=0, help="Porta HTTP local (127.0.0.1) para acordar via POST de webhook")
    p_watch.add_argument("--fail-fast", action="store_true", help="Encerra imediatamente ao detectar falha/bloqueio")

    p_mem = sub.add_parser("memory-search", help="Busca memoria semantica da malha")
    p_mem.add_argument("query", help="Consulta semantica")
    p_mem.add_argument("--limite", type=int, default=5)
    p_mem.add_argument("--tipo", default="", choices=["", "fato", "licao", "veredito"])

    p_ctrl = sub.add_parser("control", help="Cancela, pausa ou retoma tarefas")
    p_ctrl.add_argument("action", choices=["cancel", "pause", "resume"])
    p_ctrl.add_argument("ids", nargs="+")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        client = MeshClient.from_env(prefer=args.transport)

        if args.command == "status":
            summary = summarize_status(client, task_limit=args.limit)
            if args.format == "table":
                print(format_status_table(summary))
            else:
                print(json.dumps(summary, ensure_ascii=False, indent=2))
            return 0

        if args.command == "projects":
            projects = client.list_projects()
            term = args.search.strip().lower()
            if term:
                projects = [
                    p
                    for p in projects
                    if term in json.dumps(p, ensure_ascii=False).lower()
                ]
            print(json.dumps(projects, ensure_ascii=False, indent=2))
            return 0

        if args.command == "dispatch":
            if args.file:
                raw = json.loads(Path(args.file).read_text(encoding="utf-8"))
                _, tasks = normalize_batch_tasks(raw)
            elif args.stdin:
                raw = json.loads(sys.stdin.read())
                _, tasks = normalize_batch_tasks(raw)
            else:
                if not args.assignee or not args.title:
                    raise BridgeError(
                        "Informe --file, --stdin, ou --assignee e --title para tarefa unica."
                    )
                tasks = [
                    {
                        "step_id": "1",
                        "assignee": args.assignee,
                        "title": args.title,
                        "body": args.body,
                        "verify": args.verify,
                        "project": args.project,
                        "pedido": args.pedido,
                        "tier": args.tier,
                        "backend": args.backend,
                        "node": args.node,
                        "priority": args.priority,
                        "after": args.after,
                        "design": args.design,
                        "depends_on": [x.strip() for x in args.depends_on.split(",") if x.strip()],
                        "depends_on_failure": [
                            x.strip() for x in args.depends_on_failure.split(",") if x.strip()
                        ],
                        "criterios": [x.strip() for x in args.criterios.split(";") if x.strip()],
                    }
                ]
            res = dispatch_batch(
                client,
                tasks,
                dry_run=args.dry_run,
                stagger=not args.no_stagger,
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0

        if args.command == "watch":
            res = watch_tasks(
                client,
                args.ids,
                interval=args.interval,
                timeout=args.timeout,
                quiet=args.quiet,
                webhook_port=args.webhook_port,
                fail_fast=args.fail_fast,
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 1 if res.get("timed_out") else 0

        if args.command == "memory-search":
            res = client.search_memory(args.query, limit=args.limite, tipo=args.tipo)
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0

        if args.command == "control":
            res = client.control_tasks(args.action, args.ids)
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0

        parser.error("Comando desconhecido")
        return 2
    except BridgeError as exc:
        print(f"erro: {exc}", file=sys.stderr)
        return 1
    except json.JSONDecodeError as exc:
        print(f"erro JSON invalido: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
