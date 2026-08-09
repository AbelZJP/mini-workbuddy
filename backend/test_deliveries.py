from __future__ import annotations

import importlib
import asyncio
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from .storage import Store


class DeliveryServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name) / "workspace"
        self.root.mkdir()
        self.store = Store(Path(self.temp_dir.name) / "deliveries.sqlite3")
        stamp = "2026-08-09T00:00:00+00:00"
        self.store.insert(
            "workspaces",
            {
                "id": "workspace",
                "name": "测试工作空间",
                "root_path": str(self.root),
                "description": "",
                "created_at": stamp,
                "updated_at": stamp,
            },
        )
        self.store.insert(
            "tasks",
            {
                "id": "task",
                "workspace_id": "workspace",
                "title": "交付测试",
                "status": "running",
                "permission_mode": "workspace",
                "model_id": "demo",
                "current_state": "运行中",
                "selected_skill_ids": "[]",
                "selected_expert_ids": "[]",
                "created_at": stamp,
                "updated_at": stamp,
            },
        )
        self.store.insert(
            "agent_runs",
            {
                "id": "run",
                "task_id": "task",
                "status": "running",
                "current_step": "生成成果",
                "model_id": "demo",
                "permission_mode": "workspace",
                "spec": "{}",
                "error": "",
                "cancel_requested": 0,
                "started_at": stamp,
                "finished_at": None,
                "last_heartbeat": stamp,
                "created_at": stamp,
                "updated_at": stamp,
            },
        )

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_present_files_persists_primary_file_and_declared_order(self) -> None:
        """Changing delivery order would open the wrong result and lose the agent's intended handoff."""
        module = importlib.import_module("backend.delivery_service") if importlib.util.find_spec("backend.delivery_service") else None
        if module is None:
            self.fail("统一交付服务尚未实现")
        outputs = self.root / "outputs"
        outputs.mkdir()
        (outputs / "report.pdf").write_bytes(b"%PDF-1.4\n")
        (outputs / "data.csv").write_text("name,value\nA,1\n", encoding="utf-8")

        delivery = module.present_files(
            self.store,
            task_id="task",
            run_id="run",
            workspace_root=str(self.root),
            files=[
                {"path": "outputs/report.pdf", "name": "项目报告", "description": "最终交付"},
                {"path": "outputs/data.csv", "name": "数据明细"},
            ],
            summary="本次交付包含报告与数据。",
        )

        self.assertEqual(delivery["items"][0]["path"], "outputs/report.pdf")
        self.assertTrue(delivery["items"][0]["is_primary"])
        self.assertEqual(delivery["items"][0]["name"], "项目报告")
        self.assertEqual(delivery["items"][1]["path"], "outputs/data.csv")
        self.assertEqual(module.latest_delivery(self.store, "task")["id"], delivery["id"])

    def test_office_preview_failure_keeps_original_file_deliverable(self) -> None:
        """A missing converter must not discard a PPTX delivery or pretend it was previewed."""
        module = importlib.import_module("backend.delivery_service")
        outputs = self.root / "outputs"
        outputs.mkdir()
        (outputs / "brief.pptx").write_bytes(b"not a presentation")
        with patch("backend.delivery_service.shutil.which", return_value=None):
            delivery = module.present_files(
                self.store,
                task_id="task",
                run_id="run",
                workspace_root=str(self.root),
                files=[{"path": "outputs/brief.pptx"}],
            )
        item = delivery["items"][0]
        self.assertEqual(item["path"], "outputs/brief.pptx")
        self.assertEqual(item["preview_kind"], "office")
        self.assertTrue(item["preview_error"])

    def test_pptx_is_converted_to_pdf_with_page_thumbnails_when_available(self) -> None:
        """A real presentation should expose a PDF preview and selectable page images."""
        if not (shutil.which("soffice") or shutil.which("libreoffice")) or not shutil.which("pdftoppm"):
            self.skipTest("当前环境没有 LibreOffice 或 Poppler")
        module = importlib.import_module("backend.delivery_service")
        from .skill_runner import execute_skill_script

        skill_id = "user_3b34947d--ppt-generator-skill"
        skill_root = Path(__file__).resolve().parent.parent / "skills/@user_3b34947d/ppt-generator-skill"
        generated = asyncio.run(
            execute_skill_script(
                skill_id=skill_id,
                script="scripts/generate.js",
                args=["--title", "交付预览测试", "--lang", "zh"],
                output_path="outputs/preview.pptx",
                timeout_seconds=60,
                workspace_root=str(self.root),
                skill_roots={skill_id: str(skill_root)},
            )
        )
        self.assertTrue(generated["ok"], generated)

        delivery = module.present_files(
            self.store,
            task_id="task",
            run_id="run",
            workspace_root=str(self.root),
            files=[{"path": "outputs/preview.pptx"}],
        )
        item = delivery["items"][0]
        self.assertTrue(item["preview_path"].endswith(".pdf"), item)
        self.assertGreater(len(item["preview_paths"]), 0, item)
        self.assertTrue((self.root / item["preview_path"]).is_file())

    def test_fallback_delivery_uses_last_generated_artifact_as_primary(self) -> None:
        """Without a fallback, an Agent that forgets present_files leaves completed work undiscoverable."""
        module = importlib.import_module("backend.delivery_service")
        ensure_run_delivery = getattr(module, "ensure_run_delivery", None)
        if ensure_run_delivery is None:
            self.fail("任务结束自动交付尚未实现")
        outputs = self.root / "outputs"
        outputs.mkdir()
        (outputs / "draft.txt").write_text("draft", encoding="utf-8")
        (outputs / "final.txt").write_text("final", encoding="utf-8")

        delivery = ensure_run_delivery(
            self.store,
            task_id="task",
            run_id="run",
            workspace_root=str(self.root),
            tool_logs=[
                {"artifact_path": "outputs/draft.txt"},
                {"artifact_path": "outputs/final.txt"},
            ],
        )

        self.assertIsNotNone(delivery)
        self.assertEqual(delivery["source"], "fallback")
        self.assertEqual([item["path"] for item in delivery["items"]], ["outputs/final.txt", "outputs/draft.txt"])

    def test_historic_task_delivery_recovers_registered_artifacts(self) -> None:
        """Removing history recovery would leave a completed legacy task without any visible result."""
        module = importlib.import_module("backend.delivery_service")
        outputs = self.root / "outputs"
        outputs.mkdir()
        (outputs / "draft.txt").write_text("draft", encoding="utf-8")
        (outputs / "final.txt").write_text("final", encoding="utf-8")
        self.store.insert(
            "artifacts",
            {
                "id": "historic-draft",
                "task_id": "task",
                "path": "outputs/draft.txt",
                "artifact_type": "txt",
                "operation": "created",
                "previewable": 0,
                "created_at": "2026-08-09T00:01:00+00:00",
            },
        )
        self.store.add_message(
            "task",
            "assistant",
            "已生成最终文件。",
            "2026-08-09T00:02:00+00:00",
            metadata={
                "tool_logs": [
                    {
                        "id": "legacy-final",
                        "name": "旧生成工具",
                        "artifact_path": "outputs/final.txt",
                    }
                ]
            },
        )
        restore = getattr(module, "restore_historic_task_delivery", None)
        if restore is None:
            self.fail("历史任务交付恢复尚未实现")

        delivery = restore(self.store, "task", str(self.root))

        self.assertIsNotNone(delivery)
        self.assertEqual(delivery["source"], "history")
        self.assertEqual(
            [item["path"] for item in delivery["items"]],
            ["outputs/final.txt", "outputs/draft.txt"],
        )

    def test_historic_recovery_reads_late_completed_tool_event(self) -> None:
        """Limiting recovery to early delta events would hide an artifact from a long legacy Run."""
        module = importlib.import_module("backend.delivery_service")
        outputs = self.root / "outputs"
        outputs.mkdir()
        (outputs / "from-event.png").write_bytes(b"image")
        for index in range(500):
            self.store.add_run_event(
                "run",
                "assistant.delta",
                {"type": "assistant.delta", "content": str(index)},
                f"2026-08-09T00:00:{index % 60:02d}+00:00",
            )
        self.store.add_run_event(
            "run",
            "tool.completed",
            {
                "type": "tool.completed",
                "log": {
                    "id": "late-artifact",
                    "name": "旧图片工具",
                    "artifact_path": "outputs/from-event.png",
                },
            },
            "2026-08-09T00:10:00+00:00",
        )

        delivery = module.restore_historic_task_delivery(
            self.store, "task", str(self.root)
        )

        self.assertIsNotNone(delivery)
        self.assertEqual(delivery["items"][0]["path"], "outputs/from-event.png")

    def test_present_files_rejects_workspace_escape_and_repeated_delivery(self) -> None:
        """An Agent must not turn an absolute or escaped path into a user-visible download."""
        module = importlib.import_module("backend.delivery_service")
        outputs = self.root / "outputs"
        outputs.mkdir()
        (outputs / "safe.txt").write_text("safe", encoding="utf-8")
        outside = Path(self.temp_dir.name) / "outside.txt"
        outside.write_text("outside", encoding="utf-8")

        with self.assertRaises(module.DeliveryError):
            module.present_files(
                self.store,
                task_id="task",
                run_id="run",
                workspace_root=str(self.root),
                files=[{"path": "../outside.txt"}],
            )

        module.present_files(
            self.store,
            task_id="task",
            run_id="run",
            workspace_root=str(self.root),
            files=[{"path": "outputs/safe.txt"}],
        )
        with self.assertRaises(module.DeliveryError):
            module.present_files(
                self.store,
                task_id="task",
                run_id="run",
                workspace_root=str(self.root),
                files=[{"path": "outputs/safe.txt"}],
            )

    def test_latest_delivery_api_returns_persisted_delivery(self) -> None:
        """Without the task lookup endpoint, delivery cards disappear after a page refresh."""
        module = importlib.import_module("backend.delivery_service")
        runs = importlib.import_module("backend.api.routers.runs")
        latest_task_delivery = getattr(runs, "latest_task_delivery", None)
        if latest_task_delivery is None:
            self.fail("任务交付查询接口尚未实现")
        outputs = self.root / "outputs"
        outputs.mkdir()
        (outputs / "result.txt").write_text("ready", encoding="utf-8")
        expected = module.present_files(
            self.store,
            task_id="task",
            run_id="run",
            workspace_root=str(self.root),
            files=[{"path": "outputs/result.txt"}],
        )

        from unittest.mock import patch

        with patch("backend.api.routers.runs.store", self.store):
            result = asyncio.run(latest_task_delivery("task"))

        self.assertEqual(result["id"], expected["id"])

    def test_runtime_tool_log_keeps_structured_delivery(self) -> None:
        """Dropping delivery metadata from a tool result would prevent the SSE layer from opening the drawer."""
        runtime = importlib.import_module("backend.agent_runtime")
        log = runtime._tool_log(
            {
                "id": "present",
                "name": "present_files",
                "status": "completed",
                "output": '{"ok": true, "delivery": {"id": "delivery-1", "items": []}}',
            }
        )

        self.assertEqual((log.get("delivery") or {}).get("id"), "delivery-1")


if __name__ == "__main__":
    unittest.main()
