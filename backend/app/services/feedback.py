"""读者反馈领域服务：勘误任务领取、按更正刊行回执核销。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService, parse_remark_body, remark_text
from app.store import store

CLAIM_ACTIONS = {"领取勘误任务", "认领勘误任务", "领取任务", "认领任务", "领取"}
WRITEOFF_ACTIONS = {"核销勘误", "勘误核销", "凭回执核销", "回执核销", "核销"}


class FeedbackService(BaseModuleService):
    MODULE = "feedback"
    ENTITY = "反馈记录"
    OPERATION_TERM = "提交确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["古籍编号", "反馈内容", "反馈人", "反馈日期", "任务编号", "页号", "处理人", "处理结果", "备注"]
    REQUIRED_FIELDS = ["古籍编号", "反馈内容", "反馈人"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"提交确认": "待确认", "提交反馈记录": "已确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        rows = store.rows(self.MODULE)
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        # 保留任务编号、页号等勘误办理扩展字段，供更正刊行逐版留存。
        for key, value in values.items():
            entry.setdefault(key, value)
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = False
        if not entry.get("任务编号"):
            entry["任务编号"] = f"F{entry['id']}"
        rows.append(entry)
        return entry, []

    def claim(self, entry_id: int, editor: str = "") -> tuple[dict[str, Any] | None, str]:
        """编辑领取勘误任务，登记处理人并保持待办（未刊行前不得结案）。"""
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            entry["处理人"] = editor or entry.get("处理人") or "编辑"
            entry["处置状态"] = "处理中"
            entry["任务状态"] = "已领取"
            if not entry.get("任务编号"):
                entry["任务编号"] = f"F{entry['id']}"
            return entry, f"勘误任务 {entry['任务编号']} 已由 {entry['处理人']} 领取，可准备更正刊行"

    def run_action(self, entry_id: int, action: str, payload: Any = None):
        if action in CLAIM_ACTIONS:
            body = parse_remark_body(payload)
            editor = str(
                body.get("editor") or body.get("编辑") or body.get("处理人")
                or (body.get("remark") if not str(body.get("remark", "")).startswith("{") else "")
                or remark_text(payload)
            ).strip()
            return self.claim(entry_id, editor)
        if action in WRITEOFF_ACTIONS:
            from app.services.correction import CorrectionService

            body = parse_remark_body(payload)
            no = str(
                body.get("application_no") or body.get("申请编号")
                or body.get("receipt_no") or body.get("回执编号")
                or body.get("remark") or ""
            ).strip()
            return CorrectionService().write_off_for_action(entry_id, no or None)
        return super().run_action(entry_id, action, payload)
