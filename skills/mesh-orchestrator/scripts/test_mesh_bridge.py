#!/usr/bin/env python3
"""Testes unitarios do mesh_bridge.py (sem rede e sem criar tarefas reais)."""

from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import mesh_bridge  # noqa: E402


class FakeMeshClient:
    """Mock de MeshClient para testar DAG, rodizio, dry-run e fallback 503."""

    def __init__(
        self,
        alive_backends: list[str] | None = None,
        fail_503_backends: set[str] | None = None,
    ) -> None:
        self.mode = "https"
        self.target = "https://taskapi.example.com"
        self._alive = alive_backends or ["opencode", "zcode", "qoder", "gemini", "agyclaude"]
        self._fail_503 = fail_503_backends or set()
        self.created_calls: list[dict] = []
        self._seq = 0

    def list_alive_backends(self, agents=None):
        return list(self._alive)

    def create_task(self, spec: dict) -> dict:
        backend = spec.get("backend", "")
        if backend in self._fail_503:
            raise mesh_bridge.BridgeError(
                f"backend {backend} fora neste no", status_code=503
            )
        self._seq += 1
        self.created_calls.append(dict(spec))
        return {
            "id": f"task-{self._seq}",
            "backend": backend or "auto",
            "backend_fixo": bool(
                backend and spec.get("assignee") != mesh_bridge.FALLBACK_ASSIGNEE_LOCAL
            ),
        }


class TransportDetectionTests(unittest.TestCase):
    def test_prefers_https_when_token_present(self) -> None:
        mode, target = mesh_bridge.detect_transport(
            prefer="auto",
            env={"MESH_TASKAPI_TOKEN": "secret-tok", "PATH": ""},
        )
        self.assertEqual(mode, "https")
        self.assertEqual(target, mesh_bridge.DEFAULT_TASKAPI_URL)

    def test_uses_custom_taskapi_url_with_token(self) -> None:
        mode, target = mesh_bridge.detect_transport(
            prefer="auto",
            env={
                "MESH_TASKAPI_TOKEN": "tok",
                "MESH_TASKAPI_URL": "https://custom.mesh.test/",
                "PATH": "",
            },
        )
        self.assertEqual(mode, "https")
        self.assertEqual(target, "https://custom.mesh.test")

    def test_uses_meshctl_when_no_token_and_binary_exists(self) -> None:
        with mock.patch.object(mesh_bridge, "find_meshctl", return_value="/usr/bin/meshctl"):
            mode, target = mesh_bridge.detect_transport(prefer="auto", env={})
        self.assertEqual(mode, "meshctl")
        self.assertEqual(target, "/usr/bin/meshctl")

    def test_raises_when_neither_token_nor_meshctl(self) -> None:
        with mock.patch.object(mesh_bridge, "find_meshctl", return_value=None):
            with self.assertRaises(mesh_bridge.BridgeError):
                mesh_bridge.detect_transport(prefer="auto", env={})


class DagSortingTests(unittest.TestCase):
    def test_topological_order_respects_dependencies(self) -> None:
        _, tasks = mesh_bridge.normalize_batch_tasks(
            [
                {"step_id": "verify", "assignee": "shell", "title": "v", "depends_on": ["$api", "$ui"]},
                {"step_id": "api", "assignee": "ivaldi", "title": "a", "depends_on": ["$db"]},
                {"step_id": "ui", "assignee": "bifrost", "title": "u"},
                {"step_id": "db", "assignee": "urd", "title": "d"},
            ]
        )
        ordered = mesh_bridge.topological_sort_tasks(tasks)
        ids = [t["step_id"] for t in ordered]
        self.assertLess(ids.index("db"), ids.index("api"))
        self.assertLess(ids.index("api"), ids.index("verify"))
        self.assertLess(ids.index("ui"), ids.index("verify"))

    def test_detects_cycle(self) -> None:
        _, tasks = mesh_bridge.normalize_batch_tasks(
            [
                {"step_id": "a", "assignee": "ivaldi", "title": "a", "depends_on": ["$b"]},
                {"step_id": "b", "assignee": "tyr", "title": "b", "depends_on": ["$a"]},
            ]
        )
        with self.assertRaises(mesh_bridge.BridgeError) as ctx:
            mesh_bridge.topological_sort_tasks(tasks)
        self.assertIn("Ciclo", str(ctx.exception))

    def test_detects_missing_ref(self) -> None:
        _, tasks = mesh_bridge.normalize_batch_tasks(
            [{"step_id": "a", "assignee": "ivaldi", "title": "a", "depends_on": ["$ghost"]}]
        )
        with self.assertRaises(mesh_bridge.BridgeError):
            mesh_bridge.topological_sort_tasks(tasks)


class ProviderRotationAndDispatchTests(unittest.TestCase):
    def test_rotates_providers_across_tiers_and_staggers_burst(self) -> None:
        _, tasks = mesh_bridge.normalize_batch_tasks(
            [
                {"step_id": "1", "assignee": "tyr", "tier": "cheap", "title": "t1"},
                {"step_id": "2", "assignee": "bragi", "tier": "cheap", "title": "t2"},
                {"step_id": "3", "assignee": "sindri", "tier": "cheap", "title": "t3"},
                {"step_id": "4", "assignee": "ivaldi", "tier": "balanced", "title": "t4"},
                {"step_id": "5", "assignee": "urd", "tier": "deep", "title": "t5"},
                {"step_id": "6", "assignee": "ivaldi", "tier": "cheap", "title": "t6"},
                {"step_id": "7", "assignee": "ivaldi", "tier": "cheap", "title": "t7"},
                {"step_id": "8", "assignee": "ivaldi", "tier": "cheap", "title": "t8"},
                {"step_id": "9", "assignee": "ivaldi", "tier": "cheap", "title": "t9"},
                {"step_id": "10", "assignee": "shell", "tier": "zero", "title": "t10", "depends_on": ["$1", "$4"]},
            ]
        )
        client = FakeMeshClient()
        res = mesh_bridge.dispatch_batch(client, tasks, dry_run=True, stagger=True)
        self.assertTrue(res["dry_run"])
        self.assertEqual(len(client.created_calls), 0)

        by_step = {t["step_id"]: t for t in res["planned"]}
        # Cheap e Balanced alternam apenas opencode <-> qoder (preservando gemini/agyclaude do Antigravity)
        self.assertEqual(by_step["1"]["backend"], "opencode")
        self.assertEqual(by_step["2"]["backend"], "qoder")
        self.assertEqual(by_step["3"]["backend"], "opencode")
        self.assertEqual(by_step["4"]["backend"], "qoder")
        self.assertNotIn(by_step["1"]["backend"], {"gemini", "agyclaude", "zcode"})
        self.assertNotIn(by_step["4"]["backend"], {"gemini", "agyclaude", "zcode"})
        # Deep picks least used in deep pool (gemini after 2 opencode + 2 qoder)
        self.assertEqual(by_step["5"]["backend"], "gemini")
        # Cheap e balanced (steps 6-9) nunca usam gemini/agyclaude/zcode
        for sid in ("6", "7", "8", "9"):
            self.assertIn(by_step[sid]["backend"], {"opencode", "qoder"})
        # Shell forces zero-token auto/no-backend
        self.assertEqual(by_step["10"]["assignee"], mesh_bridge.FALLBACK_ASSIGNEE_LOCAL)
        self.assertEqual(by_step["10"]["backend"], "auto")

        # Soft cap opencode = 3; 4th root wave on opencode (step 9) triggers automatic stagger >= 60s
        opencode_staggered = [
            t["after"] for t in res["planned"] if t["backend"] == "opencode" and t["after"]
        ]
        self.assertTrue(any(a == "60s" for a in opencode_staggered))

    def test_security_sensitive_never_uses_opencode_and_prefers_qoder(self) -> None:
        _, tasks = mesh_bridge.normalize_batch_tasks(
            [
                {
                    "step_id": "1",
                    "assignee": "vidar",
                    "tier": "cheap",
                    "title": "Auditar secrets e IAM em producao",
                }
            ]
        )
        # Prefere qoder quando vivo antes de gastar gemini/agyclaude
        planned_qoder = mesh_bridge.assign_providers_and_stagger(
            tasks, alive_backends=["opencode", "qoder", "agyclaude", "gemini"]
        )
        self.assertEqual(planned_qoder[0]["backend"], "qoder")

        # Sem qoder vivo, cai para gemini/agyclaude (nunca opencode)
        planned_fallback = mesh_bridge.assign_providers_and_stagger(
            tasks, alive_backends=["opencode", "agyclaude", "gemini"]
        )
        self.assertNotEqual(planned_fallback[0]["backend"], "opencode")
        self.assertEqual(planned_fallback[0]["backend"], "gemini")

    def test_fallback_on_503_and_resolves_real_ids(self) -> None:
        _, tasks = mesh_bridge.normalize_batch_tasks(
            [
                {"step_id": "api", "assignee": "ivaldi", "tier": "cheap", "title": "API"},
                {
                    "step_id": "check",
                    "assignee": "shell",
                    "tier": "zero",
                    "title": "Test",
                    "depends_on": ["$api"],
                },
            ]
        )
        client = FakeMeshClient(fail_503_backends={"opencode"})
        res = mesh_bridge.dispatch_batch(client, tasks, dry_run=False)
        self.assertFalse(res["dry_run"])
        self.assertEqual(res["created"][0]["backend"], "qoder")
        self.assertEqual(res["created"][0]["id"], "task-1")
        self.assertEqual(res["created"][1]["depends_on"], ["task-1"])

    def test_meshctl_injects_mesh_motor_pedido_and_origin_chat(self) -> None:
        captured: dict = {}

        def fake_run(cmd, capture_output, text, env, timeout):
            captured["cmd"] = cmd
            captured["env"] = env
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout="tarefa criada: abc123\nresponsavel: ivaldi\nresposta vai para: painel:antigravity\n",
                stderr="",
            )

        client = mesh_bridge.MeshClient(
            mode="meshctl",
            target="/usr/local/bin/meshctl",
            runner=fake_run,
        )
        res = client.create_task(
            {
                "assignee": "ivaldi",
                "title": "Teste",
                "body": "Corpo",
                "verify": "npm test",
                "backend": "zcode",
            }
        )
        self.assertEqual(res["id"], "abc123")
        self.assertEqual(captured["env"]["MESH_MOTOR_PEDIDO"], "zcode")
        self.assertEqual(captured["env"]["MESH_ORIGIN_CHAT"], "painel:antigravity")
        self.assertIn("--backend", captured["cmd"])
        self.assertIn("zcode", captured["cmd"])

    def test_watch_summarizes_statuses_providers_and_failures(self) -> None:
        details = {
            "t1": {
                "id": "t1",
                "status": "done",
                "title": "API",
                "assignee": "ivaldi",
                "owner_node": "vps",
                "backend": "opencode",
                "modelo_usado": "opencode-go/qwen3.8-flash",
                "result": "ok",
            },
            "t2": {
                "id": "t2",
                "status": "failed",
                "title": "UI",
                "assignee": "bifrost",
                "owner_node": "local",
                "backend": "zcode",
                "modelo_usado": "",
                "result": "erro lint",
            },
            "t3": {
                "id": "t3",
                "status": "done",
                "title": "Tests",
                "assignee": "local",
                "owner_node": "vps",
                "backend": "",
                "modelo_usado": "",
                "result": "passed",
            },
        }
        client = FakeMeshClient()
        client.get_task = lambda tid: details[tid]  # type: ignore[attr-defined]
        res = mesh_bridge.watch_tasks(client, ["t1", "t2", "t3"], interval=1, timeout=10)
        self.assertFalse(res["timed_out"])
        summary = res["summary"]
        self.assertEqual(summary["total"], 3)
        self.assertEqual(summary["by_status"], {"done": 2, "failed": 1})
        self.assertEqual(
            summary["providers_used"],
            {"opencode-go/qwen3.8-flash": 1, "zcode": 1, "local": 1},
        )
        self.assertEqual(summary["failed_ids"], ["t2"])
        self.assertFalse(summary["all_done_ok"])

    def test_watch_quiet_suppresses_output_and_fail_fast_stops_early(self) -> None:
        import contextlib
        import io

        details = {
            "t1": {"id": "t1", "status": "in_progress", "title": "API", "assignee": "ivaldi"},
            "t2": {"id": "t2", "status": "failed", "title": "UI", "assignee": "bifrost", "backend": "qoder"},
        }
        client = FakeMeshClient()
        client.get_task = lambda tid: details[tid]  # type: ignore[attr-defined]

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            res = mesh_bridge.watch_tasks(
                client, ["t1", "t2"], interval=30, timeout=120, quiet=True, fail_fast=True
            )
        self.assertEqual(buf.getvalue(), "")
        self.assertFalse(res["timed_out"])
        self.assertTrue(res["fail_fast_triggered"])
        self.assertEqual(res["summary"]["by_status"], {"in_progress": 1, "failed": 1})
        self.assertIn("t2", res["summary"]["failed_ids"])


class ZeroTierFallbackAssigneeTests(unittest.TestCase):
    def test_zero_tier_uses_local_fallback_instead_of_shell(self) -> None:
        planned = mesh_bridge.assign_providers_and_stagger(
            [
                {"step_id": "z1", "title": "tz1", "tier": "zero"},
                {"step_id": "z2", "title": "tz2", "tier": "zero", "assignee": "shell"},
                {"step_id": "z3", "title": "tz3", "tier": "zero", "assignee": "limpo"},
            ],
            alive_backends=["opencode", "qoder"],
            stagger=False,
        )
        by_step = {t["step_id"]: t for t in planned}
        self.assertEqual(by_step["z1"]["assignee"], "local")
        self.assertEqual(by_step["z2"]["assignee"], "local")
        self.assertNotEqual(by_step["z1"]["assignee"], "shell")
        self.assertNotEqual(by_step["z2"]["assignee"], "shell")
        self.assertEqual(by_step["z3"]["assignee"], "limpo")
        for sid in ("z1", "z2", "z3"):
            self.assertEqual(by_step[sid]["tier"], "zero")
            self.assertEqual(by_step[sid]["backend"], "")


class LocalAssigneeTierSuppressionTests(unittest.TestCase):
    def test_local_balanced_envia_verify_backend_e_tier_zero_suprime(self) -> None:
        calls: list[dict] = []

        def fake_run(cmd, capture_output, text, env, timeout):
            calls.append({"cmd": list(cmd), "env": dict(env or {})})
            return subprocess.CompletedProcess(
                cmd, 0, stdout=f"tarefa criada: t{len(calls)}\n", stderr=""
            )

        client = mesh_bridge.MeshClient(
            mode="meshctl", target="/usr/local/bin/meshctl", runner=fake_run
        )
        planned = mesh_bridge.assign_providers_and_stagger(
            [
                {
                    "step_id": "a",
                    "assignee": "local",
                    "tier": "balanced",
                    "title": "explicita",
                    "verify": "npm test",
                    "backend": "qoder",
                },
                {
                    "step_id": "b",
                    "assignee": "local",
                    "tier": "zero",
                    "title": "zero",
                    "verify": "npm test",
                },
            ],
            alive_backends=["qoder", "opencode"],
            stagger=False,
        )
        by_step = {t["step_id"]: t for t in planned}
        self.assertEqual(by_step["a"]["tier"], "balanced")
        self.assertEqual(by_step["a"]["backend"], "qoder")

        res_a = client.create_task(by_step["a"])
        cmd_a = calls[-1]["cmd"]
        self.assertIn("--verify", cmd_a)
        self.assertIn("npm test", cmd_a)
        self.assertIn("--backend", cmd_a)
        self.assertIn("qoder", cmd_a)
        self.assertEqual(calls[-1]["env"].get("MESH_MOTOR_PEDIDO"), "qoder")
        self.assertTrue(res_a["backend_fixo"])

        res_b = client.create_task(by_step["b"])
        cmd_b = calls[-1]["cmd"]
        self.assertNotIn("--verify", cmd_b)
        self.assertNotIn("--backend", cmd_b)
        self.assertNotIn("MESH_MOTOR_PEDIDO", calls[-1]["env"])
        self.assertFalse(res_b["backend_fixo"])


if __name__ == "__main__":
    unittest.main()
