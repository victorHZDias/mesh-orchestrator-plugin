#!/usr/bin/env python3
"""Servidor web local (e portavel para nuvem) do Painel de Observabilidade da Malha Mesh.

Conecta na Task API via:
1. HTTPS direto (quando MESH_TASKAPI_TOKEN estiver no ambiente - ideal na nuvem).
2. Tunel SSH persistente local (no PC, lendo ~/.config/opencode/mesh-heimdall.env).
3. Fallback via CLI `meshctl` caso apenas o wrapper esteja disponivel.
"""

from __future__ import annotations

import argparse
import atexit
import concurrent.futures
import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

DASHBOARD_DIR = Path(__file__).resolve().parent
PLUGIN_ROOT = DASHBOARD_DIR.parent
BRIDGE_SCRIPTS_DIR = PLUGIN_ROOT / "skills" / "mesh-orchestrator" / "scripts"
PROJECTS_CATALOG_PATH = PLUGIN_ROOT / "skills" / "mesh-orchestrator" / "references" / "projects-catalog.json"
if str(BRIDGE_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_SCRIPTS_DIR))

import mesh_bridge  # noqa: E402

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = int(os.environ.get("MESH_DASHBOARD_PORT", "8787"))
SAFE_TASK_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")

RUNNING_STATUSES = {"in_progress", "running", "claimed"}
TODO_STATUSES = {"todo", "queued", "pending", "waiting", "waiting_approval"}
ERROR_STATUSES = {"failed", "error", "blocked", "rejected"}
CANCELLED_STATUSES = {"cancelled", "canceled"}


def parse_shell_env_file(path: Path) -> dict[str, str]:
    """Le arquivo .env simples (KEY=VALUE ou KEY="VALUE") sem executar shell."""
    parsed: dict[str, str] = {}
    if not path.is_file():
        return parsed
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and ((val[0] == val[-1] == '"') or (val[0] == val[-1] == "'")):
            val = val[1:-1]
        val = os.path.expandvars(os.path.expanduser(val))
        if key:
            parsed[key] = val
    return parsed


def _free_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def normalize_provider_name(task: dict[str, Any]) -> str:
    """Normaliza o nome do provedor/motor para contagem de cota no painel."""
    assignee = str(task.get("assignee") or "").strip().lower()
    if assignee == "shell":
        return "shell"
    modelo = str(task.get("modelo_usado") or "").strip().lower()
    backend = str(task.get("backend") or "").strip().lower()
    raw = modelo or backend
    if not raw:
        return "auto"
    if raw.startswith("opencode"):
        return "opencode"
    if raw.startswith("qoder"):
        return "qoder"
    if raw.startswith("zcode") or raw.startswith("glm"):
        return "zcode"
    if raw.startswith("agyclaude") or "claude" in raw:
        return "agyclaude"
    if "gemini" in raw:
        return "gemini"
    if "codex" in raw or "gpt" in raw:
        return "codex"
    return raw.split("/", 1)[0]


class PersistentSSHTunnelClient:
    """Cliente HTTP rapido usando um tunel SSH persistente ate o container taskapi."""

    def __init__(
        self,
        vps_host: str,
        ssh_key: str,
        container: str = "mesh-fb-taskapi",
    ) -> None:
        self.mode = "ssh-tunnel"
        self.vps_host = vps_host
        self.ssh_key = ssh_key
        self.container = container
        self._lock = threading.RLock()
        self._proc: subprocess.Popen[str] | None = None
        self._local_port: int = 0
        self._token: str = ""
        self._remote_ip: str = ""
        self._last_error: str = ""

    def _ssh_base_args(self) -> list[str]:
        return [
            "ssh",
            "-i",
            self.ssh_key,
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=10",
            "-o",
            "ExitOnForwardFailure=yes",
            "-o",
            "ServerAliveInterval=20",
            "-o",
            "ServerAliveCountMax=3",
        ]

    def _discover_remote(self) -> tuple[str, str]:
        ip_cmd = (
            f"docker inspect -f '{{{{range .NetworkSettings.Networks}}}}{{{{println .IPAddress}}}}{{{{end}}}}' "
            f"'{self.container}' | while read -r ip; do [ -n \"$ip\" ] || continue; "
            "if curl -fsS --max-time 2 http://$ip:8080/healthz >/dev/null; then printf '%s' \"$ip\"; exit 0; fi; done"
        )
        ip_proc = subprocess.run(
            [*self._ssh_base_args(), self.vps_host, ip_cmd],
            capture_output=True,
            text=True,
            timeout=15,
        )
        remote_ip = ip_proc.stdout.strip()
        if ip_proc.returncode != 0 or not remote_ip:
            raise mesh_bridge.BridgeError(
                f"Nao foi possivel localizar IP saudavel de {self.container}: {ip_proc.stderr.strip()}"
            )

        tok_cmd = f"docker exec {self.container} sh -lc 'printf %s \"$MESH_TASKAPI_TOKEN\"'"
        tok_proc = subprocess.run(
            [*self._ssh_base_args(), self.vps_host, tok_cmd],
            capture_output=True,
            text=True,
            timeout=15,
        )
        token = tok_proc.stdout.strip()
        if tok_proc.returncode != 0 or not token:
            raise mesh_bridge.BridgeError(
                f"Nao foi possivel obter token em memoria de {self.container}."
            )
        return remote_ip, token

    def _ensure_tunnel(self) -> tuple[str, str]:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None and self._token:
                return f"http://127.0.0.1:{self._local_port}", self._token

            self.close()
            remote_ip, token = self._discover_remote()
            port = _free_local_port()
            proc = subprocess.Popen(
                [
                    *self._ssh_base_args(),
                    "-N",
                    "-L",
                    f"127.0.0.1:{port}:{remote_ip}:8080",
                    self.vps_host,
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
            )

            deadline = time.monotonic() + 8.0
            ready = False
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    err = proc.stderr.read().strip() if proc.stderr else ""
                    raise mesh_bridge.BridgeError(
                        f"Tunel SSH encerrou prematuramente: {err}"
                    )
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.3):
                        ready = True
                        break
                except OSError:
                    time.sleep(0.1)

            if not ready:
                proc.terminate()
                raise mesh_bridge.BridgeError("Timeout aguardando abertura do tunel SSH.")

            self._proc = proc
            self._local_port = port
            self._remote_ip = remote_ip
            self._token = token
            self._last_error = ""
            return f"http://127.0.0.1:{port}", token

    def close(self) -> None:
        with self._lock:
            proc = self._proc
            self._proc = None
            self._local_port = 0
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()

    def request_json(
        self, method: str, path: str, payload: dict[str, Any] | None = None
    ) -> Any:
        last_exc: Exception | None = None
        for attempt in range(2):
            base_url, token = self._ensure_tunnel()
            url = f"{base_url}{path}"
            headers = {
                "Accept": "application/json",
                "Authorization": f"Bearer {token}",
                "User-Agent": "mesh-observatory-panel/1.0",
            }
            data = None
            if payload is not None:
                data = json.dumps(payload).encode("utf-8")
                headers["Content-Type"] = "application/json"

            req = urllib.request.Request(url, data=data, headers=headers, method=method)
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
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
                raise mesh_bridge.BridgeError(
                    f"HTTP {exc.code} em {method} {path}: {msg}", status_code=exc.code
                ) from exc
            except (urllib.error.URLError, OSError) as exc:
                last_exc = exc
                self._last_error = str(exc)
                if attempt == 0:
                    self.close()
                    continue
                raise mesh_bridge.BridgeError(f"Falha no tunel SSH: {exc}") from exc
        raise mesh_bridge.BridgeError(f"Falha no tunel SSH: {last_exc}")


class UpstreamMeshAdapter:
    """Adaptador unificado para HTTPS, tunel SSH persistente ou meshctl."""

    def __init__(
        self,
        transport: str,
        http_client: mesh_bridge.MeshClient | None = None,
        tunnel_client: PersistentSSHTunnelClient | None = None,
    ) -> None:
        self.transport = transport
        self._http = http_client
        self._tunnel = tunnel_client

    @classmethod
    def from_env(
        cls, prefer: str = "auto", env: dict[str, str] | None = None
    ) -> "UpstreamMeshAdapter":
        source_env = dict(env or os.environ)
        token = source_env.get("MESH_TASKAPI_TOKEN", "").strip()
        url = (source_env.get("MESH_TASKAPI_URL", "").strip() or mesh_bridge.DEFAULT_TASKAPI_URL).rstrip("/")

        if prefer == "https" or (prefer == "auto" and token):
            if not token:
                raise mesh_bridge.BridgeError("MESH_TASKAPI_TOKEN nao definido para modo https.")
            client = mesh_bridge.MeshClient(mode="https", target=url, token=token)
            return cls(transport="https", http_client=client)

        home = source_env.get("HOME") or str(Path.home())
        conf_path = Path(
            source_env.get("MESH_HEIMDALL_ENV")
            or Path(home) / ".config" / "opencode" / "mesh-heimdall.env"
        )
        conf = parse_shell_env_file(conf_path)
        vps_host = source_env.get("MESH_VPS") or conf.get("MESH_VPS", "")
        ssh_key = source_env.get("MESH_SSH_KEY") or conf.get("MESH_SSH_KEY", "")
        container = (
            source_env.get("MESH_TASKAPI_CONTAINER")
            or conf.get("MESH_TASKAPI_CONTAINER")
            or "mesh-fb-taskapi"
        )

        if prefer == "ssh-tunnel" or (prefer == "auto" and vps_host and ssh_key):
            if not vps_host or not ssh_key:
                raise mesh_bridge.BridgeError(
                    f"MESH_VPS e MESH_SSH_KEY necessarios em {conf_path} para tunel SSH."
                )
            tunnel = PersistentSSHTunnelClient(
                vps_host=vps_host, ssh_key=ssh_key, container=container
            )
            return cls(transport="ssh-tunnel", tunnel_client=tunnel)

        client = mesh_bridge.MeshClient.from_env(prefer="meshctl", env=source_env)
        return cls(transport="meshctl", http_client=client)

    def close(self) -> None:
        if self._tunnel is not None:
            self._tunnel.close()

    def health(self) -> dict[str, Any]:
        started = time.monotonic()
        try:
            if self._tunnel is not None:
                res = self._tunnel.request_json("GET", "/healthz")
            elif self._http is not None and self._http.mode == "https":
                res = self._http._http_json("GET", "/healthz")
            else:
                assert self._http is not None
                _ = self._http.list_agents()
                res = {"ok": True}
            latency_ms = round((time.monotonic() - started) * 1000, 1)
            return {
                "ok": True,
                "connected": True,
                "transport": self.transport,
                "latency_ms": latency_ms,
                "upstream": res if isinstance(res, dict) else {"status": "ok"},
            }
        except Exception as exc:
            latency_ms = round((time.monotonic() - started) * 1000, 1)
            return {
                "ok": False,
                "connected": False,
                "transport": self.transport,
                "latency_ms": latency_ms,
                "error": str(exc),
            }

    def list_agents(self) -> list[dict[str, Any]]:
        if self._tunnel is not None:
            res = self._tunnel.request_json("GET", "/agents")
            return res if isinstance(res, list) else []
        assert self._http is not None
        return self._http.list_agents()

    def list_backends(self, agents: list[dict[str, Any]] | None = None) -> list[str]:
        if self._tunnel is not None:
            res = self._tunnel.request_json("GET", "/backends")
            if isinstance(res, dict) and isinstance(res.get("vivos"), list):
                return [str(b) for b in res["vivos"] if b]
        assert self._http is not None
        return self._http.list_alive_backends(agents=agents)

    def list_tasks(self, limit: int = 150) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 500))
        if self._tunnel is not None:
            res = self._tunnel.request_json("GET", f"/tasks?limit={safe_limit}")
            return res if isinstance(res, list) else []
        assert self._http is not None
        return self._http.list_tasks(limit=safe_limit)

    def get_task(self, task_id: str) -> dict[str, Any]:
        if self._tunnel is not None:
            res = self._tunnel.request_json(
                "GET", f"/tasks/{urllib.parse.quote(task_id)}"
            )
            return res if isinstance(res, dict) else {}
        assert self._http is not None
        return self._http.get_task(task_id)

    def get_task_stream(self, task_id: str, limit: int = 250) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 1000))
        if self._tunnel is not None:
            res = self._tunnel.request_json(
                "GET", f"/tasks/{urllib.parse.quote(task_id)}/stream?limit={safe_limit}"
            )
            return res if isinstance(res, list) else []
        if self._http is not None and self._http.mode == "https":
            res = self._http._http_json(
                "GET", f"/tasks/{urllib.parse.quote(task_id)}/stream?limit={safe_limit}"
            )
            return res if isinstance(res, list) else []
        return []

    def get_recent_stream(
        self, limit: int = 150, window: str = "1440"
    ) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 500))
        # taskapi espera window em minutos inteiros (max 1440 = 24h)
        win_raw = str(window).strip().lower()
        if win_raw.endswith("h") and win_raw[:-1].isdigit():
            win_minutes = str(min(int(win_raw[:-1]) * 60, 1440))
        elif win_raw.isdigit():
            win_minutes = str(min(max(int(win_raw), 1), 1440))
        else:
            win_minutes = "1440"

        qs = urllib.parse.urlencode({"limit": str(safe_limit), "window": win_minutes})
        events: list[dict[str, Any]] = []
        if self._tunnel is not None:
            res = self._tunnel.request_json("GET", f"/stream/recent?{qs}")
            events = res if isinstance(res, list) else []
        elif self._http is not None and self._http.mode == "https":
            res = self._http._http_json("GET", f"/stream/recent?{qs}")
            events = res if isinstance(res, list) else []

        if events:
            return events

        # Fallback: se nao houve eventos nas ultimas 24h, agrega streams das 5 tasks mais recentes
        try:
            recent_tasks = self.list_tasks(limit=5)
            per_task_limit = max(20, safe_limit // max(1, len(recent_tasks)))
            merged: list[dict[str, Any]] = []
            for t in recent_tasks:
                tid = str(t.get("id") or "").strip()
                if not tid:
                    continue
                for ev in self.get_task_stream(tid, limit=per_task_limit):
                    if isinstance(ev, dict):
                        ev.setdefault("task_id", tid)
                        ev.setdefault("agente", t.get("assignee"))
                        ev.setdefault("no", t.get("owner_node") or t.get("node"))
                        ev.setdefault("instancia", t.get("worker_instance"))
                        ev.setdefault("modelo", t.get("modelo_usado") or t.get("backend"))
                        merged.append(ev)
            merged.sort(key=lambda e: str(e.get("ts") or ""), reverse=True)
            return merged[:safe_limit]
        except Exception:
            return []

    def control_task(self, task_id: str, action: str) -> Any:
        if action not in {"pause", "resume", "cancel"}:
            raise mesh_bridge.BridgeError(f"Acao nao suportada: {action}", status_code=400)
        if self._tunnel is not None:
            return self._tunnel.request_json(
                "POST", f"/tasks/{urllib.parse.quote(task_id)}/{action}", {}
            )
        assert self._http is not None
        return self._http.control_tasks(action, [task_id])

    def list_projects(self) -> list[dict[str, Any]]:
        try:
            if self._tunnel is not None:
                res = self._tunnel.request_json("GET", "/projects")
                return res if isinstance(res, list) else []
            if self._http is not None:
                return self._http.list_projects()
        except Exception:
            return []
        return []


def _infer_project_group(raw: dict[str, Any]) -> str:
    grupo = str(raw.get("grupo") or "").strip()
    if grupo:
        return grupo
    cliente = str(raw.get("cliente") or "").strip().lower()
    if "ig" in cliente:
        return "IG Educação"
    if "podium" in cliente:
        return "Podium Educação"
    return "Pessoal"


def _normalize_repo_url(repo: str, explicit_url: str) -> str:
    if explicit_url:
        return explicit_url
    if repo.startswith("http://") or repo.startswith("https://"):
        return repo
    if "/" in repo and "vzdapplication" not in repo:
        return f"https://github.com/{repo}"
    return ""


def load_projects_catalog(adapter: UpstreamMeshAdapter | None = None) -> dict[str, Any]:
    """Combina o catalogo portavel Zero-Secret com os projetos vivos da Task API."""
    groups_order = ["Pessoal", "IG Educação", "Podium Educação"]
    by_id: dict[str, dict[str, Any]] = {}

    if PROJECTS_CATALOG_PATH.is_file():
        try:
            raw_cat = json.loads(PROJECTS_CATALOG_PATH.read_text(encoding="utf-8"))
            if isinstance(raw_cat.get("groups"), list):
                groups_order = [str(g) for g in raw_cat["groups"] if g]
            for item in raw_cat.get("projects", []):
                pid = str(item.get("id") or "").strip()
                if not pid:
                    continue
                by_id[pid] = {
                    "id": pid,
                    "nome": str(item.get("nome") or pid),
                    "grupo": _infer_project_group(item),
                    "cliente": str(item.get("cliente") or ""),
                    "repo": str(item.get("repo") or ""),
                    "repo_url": _normalize_repo_url(str(item.get("repo") or ""), str(item.get("repo_url") or "")),
                    "caminho_local": str(item.get("caminho_local") or ""),
                    "tronco": str(item.get("tronco") or ""),
                    "stack": str(item.get("stack") or ""),
                    "producao": str(item.get("producao") or ""),
                    "source": "catalog",
                }
        except Exception:
            pass

    if adapter is not None:
        for live in adapter.list_projects():
            if not isinstance(live, dict):
                continue
            pid = str(live.get("id") or "").strip()
            if not pid:
                continue
            if pid in by_id:
                existing = by_id[pid]
                if not existing.get("producao") and live.get("producao"):
                    existing["producao"] = str(live["producao"])
                if not existing.get("tronco") and live.get("tronco"):
                    existing["tronco"] = str(live["tronco"])
                existing["in_taskapi"] = True
                continue
            repo_raw = str(live.get("repo") or "").strip()
            repo_short = repo_raw.replace("https://github.com/", "").rstrip("/") if repo_raw.startswith("https://github.com/") else repo_raw
            by_id[pid] = {
                "id": pid,
                "nome": str(live.get("nome") or pid),
                "grupo": _infer_project_group(live),
                "cliente": str(live.get("cliente") or ""),
                "repo": repo_short,
                "repo_url": _normalize_repo_url(repo_raw, ""),
                "caminho_local": str(live.get("caminho") or ""),
                "tronco": str(live.get("tronco") or ""),
                "stack": "",
                "producao": str(live.get("producao") or ""),
                "source": "taskapi",
                "in_taskapi": True,
            }

    projects_list = sorted(
        by_id.values(),
        key=lambda p: (
            groups_order.index(p["grupo"]) if p["grupo"] in groups_order else 99,
            p["nome"].lower(),
        ),
    )
    seen_groups = list(groups_order)
    for proj in projects_list:
        if proj["grupo"] not in seen_groups:
            seen_groups.append(proj["grupo"])
    return {"groups": seen_groups, "projects": projects_list}


def classify_origin(chat_id: str | None) -> str:
    """Classifica origem da tarefa (antigravity, kimura, telegram, sistema)."""
    low = str(chat_id or "").strip().lower()
    if not low:
        return "sistema"
    if "antigravity" in low:
        return "antigravity"
    if low.startswith("painel:"):
        return "kimura"
    if low.startswith("-") or re.fullmatch(r"-?\d+(?::\d+)?", low):
        return "telegram"
    return "sistema"


def build_overview(
    adapter: UpstreamMeshAdapter, task_limit: int = 150
) -> dict[str, Any]:
    """Coleta workers, backends vivos e tasks para montar o resumo do painel."""
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        f_agents = pool.submit(adapter.list_agents)
        f_tasks = pool.submit(adapter.list_tasks, task_limit)
        agents = f_agents.result()
        tasks = f_tasks.result()

    backends_alive = adapter.list_backends(agents=agents)

    worker_task_counts: Counter[str] = Counter()
    worker_error_counts: Counter[str] = Counter()
    provider_counts: Counter[str] = Counter()
    status_counts: Counter[str] = Counter()
    projects: set[str] = set()
    total_cost_usd = 0.0

    normalized_tasks: list[dict[str, Any]] = []
    for t in tasks:
        status = str(t.get("status") or "unknown").lower()
        status_counts[status] += 1
        worker_inst = str(t.get("worker_instance") or "").strip()
        if worker_inst:
            worker_task_counts[worker_inst] += 1
            if status in ERROR_STATUSES:
                worker_error_counts[worker_inst] += 1

        prov = normalize_provider_name(t)
        provider_counts[prov] += 1

        pid = str(t.get("project_id") or "").strip()
        if pid:
            projects.add(pid)

        try:
            cost = float(t.get("cost_usd") or 0.0)
        except (TypeError, ValueError):
            cost = 0.0
        total_cost_usd += cost

        raw_result = str(t.get("result") or "")
        chat_id = str(t.get("chat_id") or "")
        normalized_tasks.append(
            {
                "id": t.get("id"),
                "title": t.get("title") or "(sem titulo)",
                "status": status,
                "assignee": t.get("assignee") or "-",
                "node": t.get("owner_node") or t.get("node") or "-",
                "worker_instance": worker_inst,
                "backend": t.get("backend") or "",
                "provider": prov,
                "modelo_usado": t.get("modelo_usado") or "",
                "project_id": pid,
                "chat_id": chat_id,
                "origem": classify_origin(chat_id),
                "progress": t.get("progress") or "",
                "result_preview": raw_result[:240],
                "cost_usd": round(cost, 6),
                "depends_on": t.get("depends_on") or [],
                "created_at": t.get("created_at") or "",
                "updated_at": t.get("updated_at") or "",
            }
        )

    normalized_tasks.sort(
        key=lambda item: str(item.get("updated_at") or item.get("created_at") or ""),
        reverse=True,
    )

    workers_out: list[dict[str, Any]] = []
    local_alive = 0
    vps_alive = 0
    workers_alive = 0
    for ag in agents:
        node = str(ag.get("node") or "unknown")
        inst = str(ag.get("instance") or "")
        alive = bool(ag.get("alive"))
        if alive:
            workers_alive += 1
            if node == "local":
                local_alive += 1
            elif node == "vps":
                vps_alive += 1
        workers_out.append(
            {
                "node": node,
                "instance": inst,
                "alive": alive,
                "age_seconds": round(float(ag.get("age_seconds") or 0.0), 1),
                "last_heartbeat_at": ag.get("last_heartbeat_at") or "",
                "provider_hint": mesh_bridge.infer_provider_from_instance(inst),
                "tasks_count": worker_task_counts.get(inst, 0),
                "errors_count": worker_error_counts.get(inst, 0),
            }
        )

    workers_out.sort(key=lambda w: (w["node"], str(w["instance"])))

    done_count = status_counts.get("done", 0)
    error_count = sum(status_counts.get(s, 0) for s in ERROR_STATUSES)
    cancelled_count = sum(status_counts.get(s, 0) for s in CANCELLED_STATUSES)
    running_count = sum(status_counts.get(s, 0) for s in RUNNING_STATUSES)
    todo_count = sum(status_counts.get(s, 0) for s in TODO_STATUSES)
    finished_base = done_count + error_count
    success_rate_pct = (
        round((done_count / finished_base) * 100.0, 1) if finished_base > 0 else 100.0
    )

    return {
        "transport": adapter.transport,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "kpis": {
            "workers_alive": workers_alive,
            "workers_total": len(agents),
            "local_alive": local_alive,
            "vps_alive": vps_alive,
            "running_count": running_count,
            "todo_count": todo_count,
            "done_count": done_count,
            "error_count": error_count,
            "cancelled_count": cancelled_count,
            "total_tasks_sample": len(normalized_tasks),
            "success_rate_pct": success_rate_pct,
            "total_cost_usd": round(total_cost_usd, 4),
        },
        "backends_alive": backends_alive,
        "provider_distribution": dict(provider_counts.most_common()),
        "projects": sorted(projects),
        "workers": workers_out,
        "tasks": normalized_tasks,
    }


class DashboardHTTPServer(ThreadingHTTPServer):
    """Servidor HTTP multi-thread com adaptador compartilhado."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        adapter: UpstreamMeshAdapter,
        html_path: Path | None = None,
    ) -> None:
        self.adapter = adapter
        self.html_path = html_path or (DASHBOARD_DIR / "index.html")
        super().__init__(server_address, DashboardRequestHandler)


class DashboardRequestHandler(BaseHTTPRequestHandler):
    """Handlers REST e HTML estatico do painel."""

    server: DashboardHTTPServer

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send_json(self, status: int, payload: Any) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _send_html(self, path: Path) -> None:
        if not path.is_file():
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "index.html nao encontrado"})
            return
        raw = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        try:
            if path in ("/", "/index.html"):
                self._send_html(self.server.html_path)
                return

            if path == "/api/health":
                self._send_json(HTTPStatus.OK, self.server.adapter.health())
                return

            if path == "/api/overview":
                limit = int((qs.get("limit") or ["150"])[0])
                data = build_overview(self.server.adapter, task_limit=limit)
                self._send_json(HTTPStatus.OK, data)
                return

            if path == "/api/projects":
                self._send_json(HTTPStatus.OK, load_projects_catalog(self.server.adapter))
                return

            if path == "/api/stream/recent":
                limit = int((qs.get("limit") or ["150"])[0])
                window = (qs.get("window") or ["1440"])[0]
                events = self.server.adapter.get_recent_stream(
                    limit=limit, window=window
                )
                self._send_json(HTTPStatus.OK, {"events": events})
                return

            m_stream = re.fullmatch(r"/api/tasks/([^/]+)/stream", path)
            if m_stream:
                tid = urllib.parse.unquote(m_stream.group(1))
                if not SAFE_TASK_ID_RE.fullmatch(tid):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "task_id invalido"})
                    return
                limit = int((qs.get("limit") or ["250"])[0])
                events = self.server.adapter.get_task_stream(tid, limit=limit)
                self._send_json(HTTPStatus.OK, {"task_id": tid, "events": events})
                return

            m_task = re.fullmatch(r"/api/tasks/([^/]+)", path)
            if m_task:
                tid = urllib.parse.unquote(m_task.group(1))
                if not SAFE_TASK_ID_RE.fullmatch(tid):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "task_id invalido"})
                    return
                detail = self.server.adapter.get_task(tid)
                self._send_json(HTTPStatus.OK, detail)
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "rota nao encontrada"})
        except mesh_bridge.BridgeError as exc:
            code = exc.status_code or HTTPStatus.BAD_GATEWAY
            self._send_json(code, {"error": str(exc)})
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

    def do_POST(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        m_ctrl = re.fullmatch(r"/api/tasks/([^/]+)/(pause|resume|cancel)", parsed.path)
        if not m_ctrl:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "rota nao encontrada"})
            return

        tid = urllib.parse.unquote(m_ctrl.group(1))
        action = m_ctrl.group(2)
        if not SAFE_TASK_ID_RE.fullmatch(tid):
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "task_id invalido"})
            return

        try:
            res = self.server.adapter.control_task(tid, action)
            self._send_json(HTTPStatus.OK, {"ok": True, "id": tid, "action": action, "result": res})
        except mesh_bridge.BridgeError as exc:
            code = exc.status_code or HTTPStatus.BAD_GATEWAY
            self._send_json(code, {"error": str(exc)})
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})


def run_stdio_rpc(adapter: UpstreamMeshAdapter) -> int:
    """Loop JSON-RPC por linhas em stdin/stdout para o MCP App manter o tunel vivo."""
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        req_id: Any = None
        try:
            req = json.loads(line)
            req_id = req.get("id")
            action = str(req.get("action") or "")
            params = req.get("params") or {}
            if action == "health":
                result: Any = adapter.health()
            elif action == "overview":
                limit = int(params.get("limit") or 120)
                result = build_overview(adapter, task_limit=limit)
            elif action == "projects":
                result = load_projects_catalog(adapter)
            elif action == "task_detail":
                tid = str(params.get("task_id") or "")
                if not SAFE_TASK_ID_RE.fullmatch(tid):
                    raise mesh_bridge.BridgeError("task_id invalido", status_code=400)
                stream_limit = int(params.get("limit") or 200)
                detail = adapter.get_task(tid)
                events = adapter.get_task_stream(tid, limit=stream_limit)
                result = {"detail": detail, "events": events}
            elif action == "recent_logs":
                limit = int(params.get("limit") or 120)
                window = str(params.get("window") or "1440")
                result = {"events": adapter.get_recent_stream(limit=limit, window=window)}
            elif action == "control":
                tid = str(params.get("task_id") or "")
                act = str(params.get("control_action") or "")
                if not SAFE_TASK_ID_RE.fullmatch(tid):
                    raise mesh_bridge.BridgeError("task_id invalido", status_code=400)
                result = {"ok": True, "id": tid, "action": act, "result": adapter.control_task(tid, act)}
            else:
                raise mesh_bridge.BridgeError(f"acao desconhecida: {action}", status_code=400)

            sys.stdout.write(json.dumps({"id": req_id, "ok": True, "data": result}, ensure_ascii=False) + "\n")
            sys.stdout.flush()
        except Exception as exc:
            sys.stdout.write(json.dumps({"id": req_id, "ok": False, "error": str(exc)}, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Painel web local/nuvem para acompanhar workers, tasks e logs da malha Mesh."
    )
    parser.add_argument("--host", default=DEFAULT_HOST, help="Endereco bind (padrao: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="Porta HTTP (padrao: 8787)")
    parser.add_argument(
        "--transport",
        choices=["auto", "https", "ssh-tunnel", "meshctl"],
        default="auto",
        help="Transporte ate a Task API (padrao: auto)",
    )
    parser.add_argument(
        "--stdio-rpc",
        action="store_true",
        help="Modo worker JSON por linhas em stdin/stdout para o MCP App",
    )
    args = parser.parse_args(argv)

    adapter = UpstreamMeshAdapter.from_env(prefer=args.transport)
    atexit.register(adapter.close)

    if args.stdio_rpc:
        try:
            return run_stdio_rpc(adapter)
        finally:
            adapter.close()

    server = DashboardHTTPServer((args.host, args.port), adapter=adapter)

    def _shutdown_handler(signum: int, _frame: Any) -> None:
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, _shutdown_handler)
    signal.signal(signal.SIGTERM, _shutdown_handler)

    print(
        f"Mesh Observatory rodando em http://{args.host}:{args.port} (transporte={adapter.transport})",
        flush=True,
    )
    try:
        server.serve_forever()
    finally:
        server.server_close()
        adapter.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
