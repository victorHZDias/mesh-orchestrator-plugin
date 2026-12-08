#!/usr/bin/env python3
"""Testes unitarios do painel local Mesh Observatory (sem rede/SSH real)."""

from __future__ import annotations

import json
import sys
import threading
import unittest
import urllib.request
from pathlib import Path

DASHBOARD_DIR = Path(__file__).resolve().parent
if str(DASHBOARD_DIR) not in sys.path:
    sys.path.insert(0, str(DASHBOARD_DIR))

import server as dash_server  # noqa: E402


class FakeUpstreamAdapter:
    """Mock de UpstreamMeshAdapter para testar agregacao e endpoints HTTP."""

    def __init__(self) -> None:
        self.transport = "https"
        self.control_calls: list[tuple[str, str]] = []

    def health(self) -> dict:
        return {
            "ok": True,
            "connected": True,
            "transport": self.transport,
            "latency_ms": 12.3,
        }

    def list_agents(self) -> list[dict]:
        return [
            {
                "node": "local",
                "instance": "mesh-go-worker-opencode",
                "alive": True,
                "age_seconds": 5.2,
                "last_heartbeat_at": "2026-12-08T11:00:00-03:00",
            },
            {
                "node": "vps",
                "instance": "630a47a318e5",
                "alive": True,
                "age_seconds": 8.1,
                "last_heartbeat_at": "2026-12-08T11:00:00-03:00",
            },
            {
                "node": "vps",
                "instance": "deadbeef0000",
                "alive": False,
                "age_seconds": 600.0,
                "last_heartbeat_at": "2026-12-08T10:40:00-03:00",
            },
        ]

    def list_backends(self, agents=None) -> list[str]:
        return ["opencode", "qoder", "zcode", "gemini", "agyclaude"]

    def list_tasks(self, limit: int = 150) -> list[dict]:
        return [
            {
                "id": "t-done-1",
                "title": "API filtro unidade",
                "status": "done",
                "assignee": "ivaldi",
                "owner_node": "local",
                "worker_instance": "mesh-go-worker-opencode",
                "backend": "opencode",
                "modelo_usado": "opencode-go/qwen3.8-flash",
                "project_id": "crm-salao",
                "progress": "PR aberto",
                "result": "Tudo ok",
                "cost_usd": 0.05,
                "created_at": "2026-12-08T10:00:00-03:00",
                "updated_at": "2026-12-08T10:10:00-03:00",
            },
            {
                "id": "t-err-2",
                "title": "Migration tabela X",
                "status": "failed",
                "assignee": "urd",
                "owner_node": "vps",
                "worker_instance": "630a47a318e5",
                "backend": "qoder",
                "modelo_usado": "qoder/Efficient",
                "project_id": "podium-os",
                "progress": "falhou lint",
                "result": "erro SQL",
                "cost_usd": 0.0,
                "created_at": "2026-12-08T10:15:00-03:00",
                "updated_at": "2026-12-08T10:20:00-03:00",
            },
            {
                "id": "t-run-3",
                "title": "Rodar testes",
                "status": "in_progress",
                "assignee": "shell",
                "owner_node": "vps",
                "worker_instance": "630a47a318e5",
                "backend": "",
                "modelo_usado": "",
                "project_id": "crm-salao",
                "progress": "executando...",
                "result": "",
                "cost_usd": 0.0,
                "created_at": "2026-12-08T10:25:00-03:00",
                "updated_at": "2026-12-08T10:26:00-03:00",
            },
        ]

    def get_task(self, task_id: str) -> dict:
        return {
            "id": task_id,
            "title": "Detalhe",
            "status": "done",
            "body": "especificacao",
            "verify": "pnpm test",
            "result": "ok",
        }

    def get_task_stream(self, task_id: str, limit: int = 250) -> list[dict]:
        return [
            {
                "id": 1,
                "task_id": task_id,
                "ts": "2026-12-08T10:01:00-03:00",
                "type": "tool",
                "name": "bash",
                "text": "pnpm test -> ok",
            }
        ]

    def get_recent_stream(self, limit: int = 150, window: str = "24h") -> list[dict]:
        return [
            {
                "id": 10,
                "task_id": "t-done-1",
                "ts": "2026-12-08T10:05:00-03:00",
                "type": "assistant",
                "agente": "ivaldi",
                "no": "local",
                "instancia": "mesh-go-worker-opencode",
                "modelo": "opencode-go/qwen3.8-flash",
                "summary": "Concluido com sucesso",
            }
        ]

    def control_task(self, task_id: str, action: str) -> dict:
        self.control_calls.append((task_id, action))
        return {"status": action}

    def list_projects(self) -> list[dict]:
        return [
            {
                "id": "crm-salao",
                "nome": "IG One (CRM de salão)",
                "cliente": "IG Educacional",
                "repo": "https://github.com/IGEDUCACAO/crm-salao",
                "tronco": "development",
                "producao": "https://ig-one.igeducacao.com.br",
            },
            {
                "id": "projeto-extra-api",
                "nome": "Projeto Extra API",
                "cliente": "Podium Educacao",
                "repo": "Podium-Educacao/projeto-extra",
                "tronco": "main",
            },
        ]


class OverviewTests(unittest.TestCase):
    def test_build_overview_computes_kpis_and_providers(self) -> None:
        adapter = FakeUpstreamAdapter()
        ov = dash_server.build_overview(adapter)  # type: ignore[arg-type]
        k = ov["kpis"]
        self.assertEqual(k["workers_alive"], 2)
        self.assertEqual(k["workers_total"], 3)
        self.assertEqual(k["local_alive"], 1)
        self.assertEqual(k["vps_alive"], 1)
        self.assertEqual(k["done_count"], 1)
        self.assertEqual(k["error_count"], 1)
        self.assertEqual(k["running_count"], 1)
        self.assertEqual(k["success_rate_pct"], 50.0)
        self.assertEqual(ov["provider_distribution"], {"opencode": 1, "qoder": 1, "shell": 1})
        self.assertEqual(ov["projects"], ["crm-salao", "podium-os"])
        self.assertEqual(ov["tasks"][0]["id"], "t-run-3")

    def test_load_projects_catalog_groups_all_clients(self) -> None:
        adapter = FakeUpstreamAdapter()
        cat = dash_server.load_projects_catalog(adapter)  # type: ignore[arg-type]
        self.assertEqual(cat["groups"], ["Pessoal", "IG Educação", "Podium Educação"])
        by_id = {p["id"]: p for p in cat["projects"]}
        self.assertIn("atraimais", by_id)
        self.assertIn("crm-salao", by_id)
        self.assertIn("podium-os", by_id)
        self.assertIn("projeto-extra-api", by_id)
        self.assertEqual(by_id["projeto-extra-api"]["grupo"], "Podium Educação")


class DashboardServerHTTPTests(unittest.TestCase):
    def setUp(self) -> None:
        self.adapter = FakeUpstreamAdapter()
        self.srv = dash_server.DashboardHTTPServer(
            ("127.0.0.1", 0),
            adapter=self.adapter,  # type: ignore[arg-type]
            html_path=DASHBOARD_DIR / "index.html",
        )
        self.port = self.srv.server_address[1]
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()

    def _get(self, path: str) -> tuple[int, bytes]:
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=5) as resp:
            return resp.status, resp.read()

    def test_serves_html_and_api_endpoints(self) -> None:
        status, html = self._get("/")
        self.assertEqual(status, 200)
        self.assertIn(b"Mesh Observatory", html)

        _, raw_health = self._get("/api/health")
        health = json.loads(raw_health)
        self.assertTrue(health["ok"])
        self.assertNotIn("token", raw_health.decode("utf-8").lower())

        _, raw_ov = self._get("/api/overview")
        ov = json.loads(raw_ov)
        self.assertEqual(ov["kpis"]["workers_alive"], 2)

        _, raw_task = self._get("/api/tasks/t-done-1")
        self.assertEqual(json.loads(raw_task)["id"], "t-done-1")

        _, raw_stream = self._get("/api/tasks/t-done-1/stream")
        self.assertEqual(len(json.loads(raw_stream)["events"]), 1)

        _, raw_recent = self._get("/api/stream/recent")
        self.assertEqual(len(json.loads(raw_recent)["events"]), 1)

        _, raw_projects = self._get("/api/projects")
        projects_payload = json.loads(raw_projects)
        self.assertGreater(len(projects_payload["projects"]), 25)

    def test_post_control_task(self) -> None:
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/tasks/t-run-3/cancel",
            data=b"{}",
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            body = json.loads(resp.read())
        self.assertTrue(body["ok"])
        self.assertEqual(self.adapter.control_calls, [("t-run-3", "cancel")])


if __name__ == "__main__":
    unittest.main()
