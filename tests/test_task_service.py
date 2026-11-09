# -*- coding: utf-8 -*-
"""Business-task acceptance: preview, idempotency, authorization and stale checks."""
import pytest

from src.config.settings import Config
from src.data.database import Database
from src.data.importer import DataImporter
from src.knowledge.knowledge_base import KnowledgeBase
from src.orchestration.task_service import TaskError, TaskService


@pytest.fixture
def service(tmp_path):
    cfg = Config()
    cfg.database.path = str(tmp_path / "task.db")
    db = Database(cfg)
    DataImporter(db).import_from_excel(cfg.assets_dir / "02_示例数据.xlsx")
    kb = KnowledgeBase(db)
    kb.bootstrap()
    svc = TaskService(db)
    yield svc
    db.close()


def test_write_is_preview_then_atomic_confirm(service):
    task = service.create("U001", "C001", "purpose", {
        "invoice_id": "F002", "value": "购买打印纸", "month": 9, "year": 2026,
    }, "task_preview_001")
    assert task["status"] == "waiting_confirmation"
    assert service.db.get_invoice("C001", "F002").purpose in (None, "")

    saved = service.confirm(task["id"], "U001")
    assert saved["status"] == "completed"
    assert service.db.get_invoice("C001", "F002").purpose == "购买打印纸"
    assert service.confirm(task["id"], "U001")["id"] == task["id"]


def test_request_key_is_idempotent_and_scoped(service):
    params = {"month": 9, "year": 2026}
    first = service.create("U001", "C001", "review", params, "review_key_001")
    retry = service.create("U001", "C001", "review", params, "review_key_001")
    assert retry["id"] == first["id"]
    with pytest.raises(TaskError, match="不同内容"):
        service.create("U001", "C001", "compliance", params, "review_key_001")


def test_permission_and_concurrent_edit_are_rejected(service):
    with pytest.raises(TaskError, match="修改权限"):
        service.create("U002", "C001", "purpose", {
            "invoice_id": "F002", "value": "不应保存", "month": 9, "year": 2026,
        }, "readonly_key_001")
    task = service.create("U001", "C001", "purpose", {
        "invoice_id": "F003", "value": "快递费", "month": 9, "year": 2026,
    }, "stale_key_001")
    service.db.update_invoice_purpose("C001", "F003", "其他用途")
    with pytest.raises(TaskError, match="预览已失效"):
        service.confirm(task["id"], "U001")
    assert service.db.get_invoice("C001", "F003").purpose == "其他用途"
