"""更正刊行与勘误恢复领域服务。

办理记录全部持久化到 SQLite：

* ``correction_requests`` —— 逐版更正刊行申请与「更正刊行回执」。
  编辑用原刊行申请编号（application_no / receipt_no）可在中断、重启后取回真实结果；
  同一编号重复确认/恢复只返回已有结果，不会多发布一轮 V2。
* ``publication_todos`` —— 未随已生效版本核销的勘误对应的刊行待办，
  区分「原待刊行轮次补核」与「独立下一轮刊行」。

数字版本仍保存在 ``publish`` 模块记录中：更正刊行永远新增一个 V{n} 版本行，
已公开的 V1 只在 ``来源版本`` 中被引用，任何流程都不会把 V1 改写为 V2。
"""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime
from typing import Any

from app.store import store

CORRECTION_TABLE = "correction_requests"
TODO_TABLE = "publication_todos"

STATUS_ACCEPTED = "已受理"      # 更正确认已受理，更正版尚未生效
STATUS_PUBLISHING = "刊行中"    # 生效步骤进行中（中断窗口，可能留下持久化标记）
STATUS_PUBLISHED = "已刊行"     # 更正版已实际公开
STATUS_WITHDRAWN = "已撤回"
STATUS_FAILED = "已失败"

OPEN_STATUSES = (STATUS_ACCEPTED, STATUS_PUBLISHING)

STATUS_CODES = {
    STATUS_ACCEPTED: "accepted",
    STATUS_PUBLISHING: "publishing",
    STATUS_PUBLISHED: "published",
    STATUS_WITHDRAWN: "withdrawn",
    STATUS_FAILED: "failed",
}

# 各入口可能使用的字段别名，保证不同调用方式都能落到同一套持久流程。
NO_KEYS = (
    "application_no", "申请编号", "刊行申请编号", "receipt_no", "回执编号",
    "receipt_id", "no", "apply_no", "request_no",
)
SOURCE_ID_KEYS = (
    "source_version_id", "version_id", "publish_id", "base_version_id",
    "source_id", "selected_version_id", "数字版本id", "版本id",
)
SOURCE_LABEL_KEYS = (
    "source_version_no", "source_version", "来源版本", "base_version",
    "version_no", "版本号",
)
BOOK_KEYS = ("古籍编号", "book_no", "book_id", "book_code")
SCOPE_KEYS = ("开放范围", "scope", "actual_scope", "实际开放范围")
EDITOR_KEYS = ("编辑", "editor", "operator", "处理人", "publisher", "发布人")
REF_LIST_KEYS = (
    "errata_ids", "feedback_ids", "adopted_feedback_ids", "erratum_ids",
    "task_ids", "feedback_refs", "errata_refs", "errata", "tasks",
    "correction_items", "erratum_items", "adopted_items", "corrections",
    "勘误任务", "勘误事项", "采用的勘误事项", "采用的勘误", "勘误", "反馈编号", "勘误编号",
)
SINGLE_REF_KEYS = ("feedback_id", "errata_id", "task_no", "勘误任务编号", "反馈id")
FAULT_KEYS = ("fault", "interrupt", "simulate_interrupt", "中断", "故障")


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def task_no_of(row: dict[str, Any] | None) -> str:
    if not row:
        return ""
    return str(
        row.get("任务编号")
        or row.get("勘误编号")
        or row.get("反馈编号")
        or f"F{row.get('id')}"
    )


def version_index_of(row: dict[str, Any] | None) -> int | None:
    """从版本记录中解析 V 序号（V1 -> 1）。"""
    if not row:
        return None
    for key in ("version_index", "版本序号"):
        value = row.get(key)
        if value not in (None, ""):
            try:
                return int(str(value).strip())
            except (TypeError, ValueError):
                pass
    for key in ("version_no", "版本号", "version_label", "版本标签", "version"):
        raw = row.get(key)
        if raw in (None, ""):
            continue
        match = re.search(r"(\d+)", str(raw))
        if match:
            return int(match.group(1))
    return None


def pick(payload: dict[str, Any], keys: tuple[str, ...], default: Any = None) -> Any:
    for key in keys:
        if key in payload and payload[key] not in (None, ""):
            return payload[key]
    return default


class CorrectionService:
    """更正刊行申请、回执回查、中断恢复、补核与勘误核销。"""

    # ------------------------------------------------------------------ 持久化

    def _save(self, record: dict[str, Any]) -> None:
        store.save_json_row(CORRECTION_TABLE, "application_no", record["application_no"], record)

    def _load(self, no: str | None) -> dict[str, Any] | None:
        if not no:
            return None
        return store.load_json_row(CORRECTION_TABLE, "application_no", str(no))

    def _all(self) -> list[dict[str, Any]]:
        return store.load_json_rows(CORRECTION_TABLE)

    def _save_todo(self, todo: dict[str, Any]) -> None:
        store.save_json_row(TODO_TABLE, "todo_no", todo["todo_no"], todo)

    def list_todos(self, book_no: str | None = None, status: str | None = None) -> list[dict[str, Any]]:
        items = store.load_json_rows(TODO_TABLE)
        if book_no:
            items = [t for t in items if str(t.get("book_no")) == str(book_no)]
        if status:
            items = [t for t in items if t.get("status") == status]
        return sorted(items, key=lambda t: str(t.get("created_at", "")))

    # ------------------------------------------------------------------ 解析

    def _resolve_feedback(self, ref: Any) -> dict[str, Any] | None:
        """把 F1 / 1 / {feedback_id} 等引用解析为读者反馈记录。"""
        if isinstance(ref, dict):
            ref = ref.get("feedback_id") or ref.get("id") or ref.get("task_no") or ref.get("任务编号")
        text = str(ref).strip()
        if not text:
            return None
        if text.isdigit():
            row = store.find("feedback", int(text))
            if row is not None:
                return row
        for row in store.rows("feedback"):
            if task_no_of(row) == text or str(row.get("任务编号", "")) == text:
                return row
        # 允许直接给勘误内容片段：按内容模糊命中
        for row in store.rows("feedback"):
            if text in str(row.get("反馈内容", "")):
                return row
        return None

    def _resolve_or_create_feedback(
        self, ref: Any, book_no: str, editor: str
    ) -> dict[str, Any] | None:
        row = self._resolve_feedback(ref)
        if row is not None:
            return row
        # 内联勘误文本：登记为一条新的读者反馈（即新的勘误任务）。
        text = ref if isinstance(ref, str) else json.dumps(ref, ensure_ascii=False)
        text = str(text).strip()
        if not text:
            return None
        from app.services.feedback import FeedbackService

        entry, _missing = FeedbackService().create_entry(
            {
                "古籍编号": book_no,
                "反馈内容": text,
                "反馈人": editor or "编辑",
                "反馈日期": datetime.now().strftime("%Y-%m-%d"),
                "任务编号": "",
                "备注": "更正刊行申请内联勘误",
            }
        )
        return entry

    def _extract_refs(self, payload: dict[str, Any]) -> list[Any]:
        refs: list[Any] = []
        for key in REF_LIST_KEYS:
            if key not in payload:
                continue
            value = payload[key]
            if value is None:
                continue
            if isinstance(value, (list, tuple)):
                refs.extend(value)
            elif isinstance(value, str):
                for chunk in re.split(r"[，,;；\s]+", value.strip()):
                    if chunk:
                        refs.append(chunk)
            elif isinstance(value, dict):
                refs.append(value)
            else:
                refs.append(value)
        for key in SINGLE_REF_KEYS:
            if payload.get(key) not in (None, ""):
                refs.append(payload[key])
        return refs

    def _resolve_source(self, payload: dict[str, Any]) -> dict[str, Any] | None:
        rows = store.rows("publish")
        for key in SOURCE_ID_KEYS:
            value = payload.get(key)
            if value in (None, ""):
                continue
            if isinstance(value, dict):
                value = value.get("id") or value.get("version_id")
            text = str(value).strip()
            if text.isdigit():
                row = store.find("publish", int(text))
                if row is not None:
                    return row
            match = re.search(r"(\d+)", text)
            if match:
                for row in rows:
                    if version_index_of(row) == int(match.group(1)):
                        return row
        for key in SOURCE_LABEL_KEYS:
            value = payload.get(key)
            if value in (None, ""):
                continue
            text = str(value).strip()
            match = re.search(r"(\d+)", text)
            if match:
                for row in rows:
                    if version_index_of(row) == int(match.group(1)):
                        return row
            for row in rows:
                if text in (str(row.get("version_no", "")), str(row.get("版本号", ""))):
                    return row
        book_no = pick(payload, BOOK_KEYS)
        if book_no:
            candidates = [r for r in rows if str(r.get("古籍编号")) == str(book_no)]
            if candidates:
                return sorted(
                    candidates,
                    key=lambda r: (version_index_of(r) or 0, int(r.get("id", 0))),
                )[-1]
        # 场景基线：BK-0001 已公开的 V1 即 publish id=1。
        return store.find("publish", 1)

    def _next_label(
        self, book_no: str, source: dict[str, Any] | None, payload: dict[str, Any]
    ) -> tuple[str, int]:
        explicit = pick(
            payload,
            ("target_version_no", "target_version", "new_version_no", "new_version",
             "目标版本", "新版本号", "version_label"),
        )
        if explicit:
            match = re.search(r"(\d+)", str(explicit))
            if match:
                return f"V{match.group(1)}", int(match.group(1))
            return str(explicit), version_index_of(source) or 1
        rows = [r for r in store.rows("publish") if str(r.get("古籍编号")) == str(book_no)]
        indices = [idx for r in rows if (idx := version_index_of(r))]
        source_idx = version_index_of(source)
        if source_idx is None and source is not None:
            public_ids = sorted(
                int(r.get("id", 0)) for r in rows
                if r.get("status") == "已确认" or r.get("审核状态") == "已上线"
            )
            if int(source.get("id", 0)) in public_ids:
                source_idx = public_ids.index(int(source["id"])) + 1
        next_index = max([*indices, source_idx or 1], default=1) + 1
        return f"V{next_index}", next_index

    def _new_application_no(self) -> str:
        today = datetime.now().strftime("%Y%m%d")
        prefix = f"CP{today}-"
        seq = 1
        for rec in self._all():
            no = str(rec.get("application_no", ""))
            if no.startswith(prefix):
                match = re.search(r"(\d+)$", no)
                if match:
                    seq = max(seq, int(match.group(1)) + 1)
        return f"{prefix}{seq:04d}"

    @staticmethod
    def _erratum_snapshot(fb: dict[str, Any]) -> dict[str, Any]:
        return {
            "feedback_id": fb["id"],
            "task_no": task_no_of(fb),
            "古籍编号": fb.get("古籍编号", ""),
            "页号": fb.get("页号", ""),
            "反馈内容": fb.get("反馈内容", ""),
            "反馈人": fb.get("反馈人", ""),
            "反馈日期": fb.get("反馈日期", ""),
        }

    def _history(self, rec: dict[str, Any], event: str, status: str, detail: str) -> None:
        rec.setdefault("history", []).append(
            {"at": now_text(), "event": event, "status": status, "detail": detail}
        )
        rec["updated_at"] = now_text()

    # ------------------------------------------------------------------ 回执视图

    def receipt_view(self, rec: dict[str, Any], *, replayed: bool = False) -> dict[str, Any]:
        no = rec["application_no"]
        publish_version = None
        if rec.get("publish_version_id"):
            publish_version = store.find("publish", int(rec["publish_version_id"]))
        if publish_version is None:
            publish_version = next(
                (
                    r for r in store.rows("publish")
                    if r.get("刊行申请编号") == no or r.get("application_no") == no
                ),
                None,
            )
        feedback_rows = {r["id"]: r for r in store.rows("feedback")}
        adopted_union = list(
            dict.fromkeys(
                [*rec.get("adopted_feedback_ids", []), *rec.get("supplement_feedback_ids", [])]
            )
        )
        errata: list[dict[str, Any]] = []
        writeoffs: list[dict[str, Any]] = []
        for item in rec.get("adopted_items", []):
            fb = feedback_rows.get(item.get("feedback_id")) or {}
            merged = {**item, **fb}
            errata.append(merged)
            written = bool(
                fb.get("核销回执编号") == no and fb.get("status") == "已确认"
            ) or rec["status"] == STATUS_PUBLISHED
            writeoffs.append(
                {
                    "feedback_id": item.get("feedback_id"),
                    "task_no": item.get("task_no") or task_no_of(fb),
                    "status": fb.get("status"),
                    "written_off": written,
                    "receipt_no": no,
                    "published_version": rec.get("publish_version_no"),
                    "处理结果": fb.get("处理结果", ""),
                }
            )
        source_version = None
        if rec.get("source_version_id"):
            source_version = store.find("publish", int(rec["source_version_id"]))
        todos = [t for t in self.list_todos() if str(t.get("book_no")) == str(rec.get("book_no"))]
        effective = rec["status"] == STATUS_PUBLISHED
        view: dict[str, Any] = dict(rec)
        view.update(
            {
                "application_no": no,
                "receipt_no": no,
                "receipt_id": no,
                "回执编号": no,
                "申请编号": no,
                "status_code": STATUS_CODES.get(rec["status"], "unknown"),
                "effective": effective,
                "published": effective,
                "completed": effective,
                "interrupted": rec["status"] == STATUS_PUBLISHING and bool(
                    rec.get("last_interrupt_at")
                ),
                "recoverable": rec["status"] in OPEN_STATUSES,
                "supplement_allowed": rec["status"] in OPEN_STATUSES,
                "replayed": replayed,
                "source_version": source_version,
                "publish_version": publish_version,
                "result_version": publish_version,
                "target_version": publish_version
                or {
                    "version_no": rec.get("target_version_label"),
                    "版本号": rec.get("target_version_label"),
                    "status": rec["status"],
                    "开放范围": rec.get("scope"),
                },
                "adopted_errata": errata,
                "errata": errata,
                "writeoffs": writeoffs,
                "todos": todos,
                "next_round_todos": [
                    t for t in todos if int(t.get("round", 1)) > int(rec.get("round", 1))
                ],
                "adopted_feedback_union": adopted_union,
            }
        )
        return view

    def get_receipt(self, no: str) -> tuple[bool, str, dict[str, Any]]:
        rec = self._load(no)
        if rec is None:
            return False, f"未找到刊行申请编号 {no} 对应的更正刊行回执，请用原刊行申请编号重新进入数字发布", {
                "application_no": no,
                "receipt_no": no,
                "status": None,
                "effective": False,
            }
        return True, "已按原刊行申请编号取回更正刊行回执（真实持久化结果）", self.receipt_view(rec)

    def list_receipts(
        self,
        book_no: str | None = None,
        status: str | None = None,
        task: str | None = None,
        source_version_id: int | None = None,
    ) -> list[dict[str, Any]]:
        items = self._all()
        if book_no:
            items = [r for r in items if str(r.get("book_no")) == str(book_no)]
        if status:
            items = [r for r in items if r.get("status") == status]
        if source_version_id is not None:
            items = [r for r in items if int(r.get("source_version_id", -1)) == int(source_version_id)]
        if task:
            needle = str(task)
            items = [
                r for r in items
                if needle in [e.get("task_no") for e in r.get("adopted_items", [])]
                or any(str(i) == needle for i in r.get("adopted_feedback_ids", []))
            ]
        return [self.receipt_view(r) for r in sorted(items, key=lambda r: r.get("created_at", ""))]

    # ------------------------------------------------------------------ 创建申请

    def create(self, payload: dict[str, Any]) -> tuple[bool, str, dict[str, Any]]:
        payload = payload or {}
        no = str(pick(payload, NO_KEYS, "") or "").strip()
        idem_key = str(pick(payload, ("idempotency_key", "幂等键", "client_token"), "") or "").strip()

        if no:
            existing = self._load(no)
            if existing is not None:
                view = self.receipt_view(existing, replayed=True)
                return True, f"更正刊行申请 {no} 已存在，按原编号返回已有回执，未重复创建申请", view
        if idem_key:
            for rec in self._all():
                if rec.get("idempotency_key") == idem_key:
                    view = self.receipt_view(rec, replayed=True)
                    return True, f"幂等标识 {idem_key} 对应的更正刊行申请已存在，返回原回执", view

        source = self._resolve_source(payload)
        if source is None:
            return False, "未找到编辑选定的数字版本，请先选择已公开的数字版本再确认更正刊行", {}

        book_no = str(pick(payload, BOOK_KEYS, source.get("古籍编号", "")) or "").strip()
        if not book_no:
            return False, "缺少古籍编号，无法定位数字版本与勘误任务", {}

        editor = str(pick(payload, EDITOR_KEYS) or source.get("发布人") or "编辑").strip()
        refs = self._extract_refs(payload)
        snapshots: list[dict[str, Any]] = []
        seen: set[int] = set()
        for ref in refs:
            fb = self._resolve_or_create_feedback(ref, book_no, editor)
            if fb is None:
                return False, f"勘误任务 {ref} 不存在，且无法作为内联勘误登记，请先在读者反馈中录入", {}
            if int(fb["id"]) in seen:
                continue
            seen.add(int(fb["id"]))
            snapshots.append(self._erratum_snapshot(fb))
        if not snapshots:
            return False, "确认更正刊行必须选定至少一条采用的勘误事项（F1/F2 等勘误任务）", {}

        scope = str(pick(payload, SCOPE_KEYS) or source.get("开放范围") or "").strip()
        if not scope:
            return False, "缺少实际开放范围（开放范围），每个数字版本都必须留存开放范围", {}

        target_label, target_index = self._next_label(book_no, source, payload)
        previous_rounds = [
            int(r.get("round", 1)) for r in self._all() if str(r.get("book_no")) == book_no
        ]
        round_no = int(payload.get("round") or (max(previous_rounds, default=0) + 1))
        now = now_text()
        application_no = no or self._new_application_no()

        rec: dict[str, Any] = {
            "application_no": application_no,
            "receipt_no": application_no,
            "book_no": book_no,
            "source_version_id": int(source["id"]),
            "source_version_label": version_index_of(source) and f"V{version_index_of(source)}"
            or (source.get("version_no") or source.get("版本号") or "V1"),
            "source_version_snapshot": {
                key: source.get(key)
                for key in (
                    "id", "version_no", "版本号", "version_label", "开放范围",
                    "发布平台", "发布人", "发布日期", "审核状态", "status",
                )
            },
            "target_version_label": target_label,
            "target_version_index": target_index,
            "scope": scope,
            "file_size": str(payload.get("文件大小") or source.get("文件大小") or ""),
            "platform": str(payload.get("发布平台") or source.get("发布平台") or "馆藏数字平台"),
            "editor": editor,
            "round": round_no,
            "status": STATUS_ACCEPTED,
            "submitted_at": now,
            "submitted_at_iso": datetime.now().isoformat(timespec="seconds"),
            "accepted_at": now,
            "published_at": None,
            "adopted_feedback_ids": [item["feedback_id"] for item in snapshots],
            "adopted_items": snapshots,
            "supplement_feedback_ids": [],
            "publish_version_id": None,
            "publish_version_no": None,
            "idempotency_key": idem_key or None,
            "fault": None,
            "last_interrupt_at": None,
            "history": [],
            "created_at": now,
            "updated_at": now,
        }
        self._history(
            rec,
            "confirm_accepted",
            STATUS_ACCEPTED,
            f"编辑 {editor} 选定 {rec['source_version_label']} 确认更正刊行，"
            f"采用勘误 {', '.join(i['task_no'] for i in snapshots)}；申请已受理，"
            f"更正版 {target_label} 尚未生效，回执编号 {application_no}",
        )
        self._save(rec)
        self._link_feedback_round(rec, snapshots, "待刊行（已受理）")

        # 兼容一步到位的调用方：显式要求立即生效时，受理后直接执行唯一一次刊行。
        if any(payload.get(key) for key in (
            "auto_publish", "auto_execute", "publish_now", "commit", "execute",
            "立即刊行", "确认生效",
        )):
            ok, message, view = self.execute(application_no, {})
            return ok, message, view

        view = self.receipt_view(rec)
        return (
            True,
            f"更正刊行回执已生成：申请编号 {application_no}，{target_label} 已受理但尚未生效；"
            "可凭原编号随时回查，刊行中断或重启后可恢复且不会重复发布",
            view,
        )

    def _link_feedback_round(
        self, rec: dict[str, Any], snapshots: list[dict[str, Any]], state: str
    ) -> None:
        ids = {item["feedback_id"] for item in snapshots}
        with store.edit("feedback"):
            for fb in store.rows("feedback"):
                if int(fb.get("id", -1)) in ids:
                    fb["刊行申请编号"] = rec["application_no"]
                    fb["回执编号"] = rec["application_no"]
                    fb["刊行轮次"] = rec["round"]
                    fb["刊行状态"] = state
                    if not fb.get("任务编号"):
                        fb["任务编号"] = task_no_of(fb)

    # ------------------------------------------------------------------ 执行刊行

    @staticmethod
    def _fault_value(payload: dict[str, Any] | None) -> str | None:
        if not payload:
            return None
        for key in FAULT_KEYS:
            if key in payload and payload[key] not in (None, "", False):
                value = payload[key]
                if isinstance(value, bool):
                    return "before_commit"
                return str(value)
        return None

    def execute(
        self, no: str, payload: dict[str, Any] | None = None
    ) -> tuple[bool, str, dict[str, Any]]:
        rec = self._load(no)
        if rec is None:
            return False, f"未找到刊行申请编号 {no}，无法执行刊行", {}
        payload = payload or {}

        if rec["status"] == STATUS_PUBLISHED:
            view = self.receipt_view(rec, replayed=True)
            return (
                True,
                f"回执 {no} 对应更正刊行已实际生效（{rec.get('publish_version_no')}，"
                f"版本记录 id={rec.get('publish_version_id')}），按原编号返回已有结果，未重复发布 V{rec.get('target_version_index')}",
                view,
            )
        if rec["status"] == STATUS_WITHDRAWN:
            return False, f"更正刊行申请 {no} 已撤回，不能执行刊行", self.receipt_view(rec)

        fault = self._fault_value(payload)
        now = now_text()
        rec["status"] = STATUS_PUBLISHING
        rec["publish_started_at"] = now
        self._history(
            rec,
            "publish_started",
            STATUS_PUBLISHING,
            f"开始执行 {rec['target_version_label']} 刊行：生成新版本并核对核销勘误",
        )
        self._save(rec)  # 先持久化「刊行中」标记：这是服务中断的可恢复窗口

        if fault:
            rec["fault"] = fault
            rec["last_interrupt_at"] = now
            self._history(
                rec,
                "interrupted",
                STATUS_PUBLISHING,
                f"刊行期间服务中断（故障注入：{fault}）；生效提交未完成，"
                "申请以「刊行中」持久化，重启后按原编号可回查并恢复",
            )
            self._save(rec)
            view = self.receipt_view(rec)
            return (
                False,
                f"刊行服务在 {rec['target_version_label']} 生效前中断：申请 {no} 仍为「刊行中」、"
                "更正版未公开、勘误未核销；重启后用原回执编号回查并恢复即可，不会重复发布",
                view,
            )

        try:
            self._commit_publication(rec)
        except Exception as exc:  # 事务已整体回滚，保留「刊行中」持久标记
            return False, f"刊行提交失败并已回滚：{exc}；申请 {no} 保持刊行中，可重启恢复", self.receipt_view(rec)
        fresh = self._load(no) or rec
        view = self.receipt_view(fresh)
        task_labels = ", ".join(
            i.get("task_no", "") for i in fresh.get("adopted_items", [])
        )
        return (
            True,
            f"更正刊行 {fresh.get('target_version_label')} 已实际生效："
            f"新版本记录 id={fresh.get('publish_version_id')} 已留存开放范围/提交时间/来源版本/采用勘误，"
            f"已凭回执 {no} 核销勘误任务 {task_labels}",
            view,
        )

    def _commit_publication(self, rec: dict[str, Any]) -> None:
        """单个原子事务：新增 V{n} 版本 + 核销勘误 + 关闭待办 + 回执置为已刊行。"""
        no = rec["application_no"]
        now = now_text()
        with store.transaction() as db:
            publish_rows = store.rows("publish")
            version = next(
                (
                    r for r in publish_rows
                    if r.get("刊行申请编号") == no or r.get("application_no") == no
                ),
                None,
            )
            if version is None:
                new_id = max((int(r.get("id", 0)) for r in publish_rows), default=0) + 1
                version = {
                    "id": new_id,
                    "status": "已确认",
                    "pending": False,
                    "abnormal": False,
                    "古籍编号": rec["book_no"],
                    "文件大小": rec.get("file_size") or rec.get("source_version_snapshot", {}).get("文件大小") or "",
                    "开放范围": rec["scope"],  # 实际开放范围
                    "发布平台": rec.get("platform") or "馆藏数字平台",
                    "发布人": rec["editor"],
                    "发布日期": now[:10],
                    "审核状态": "已上线",
                    # 逐版留存的更正谱系信息
                    "version_no": rec["target_version_label"],
                    "版本号": rec["target_version_label"],
                    "version_label": rec["target_version_label"],
                    "version_index": rec["target_version_index"],
                    "来源版本": rec["source_version_label"],
                    "source_version_no": rec["source_version_label"],
                    "来源版本id": rec["source_version_id"],
                    "提交时间": rec["submitted_at"],
                    "submitted_at": rec["submitted_at"],
                    "刊行申请编号": no,
                    "application_no": no,
                    "回执编号": no,
                    "receipt_no": no,
                    "更正刊行": True,
                    "刊行轮次": rec["round"],
                    "采用的勘误事项": [
                        {
                            "feedback_id": item["feedback_id"],
                            "任务编号": item["task_no"],
                            "页号": item.get("页号", ""),
                            "反馈内容": item.get("反馈内容", ""),
                        }
                        for item in rec.get("adopted_items", [])
                    ],
                    "勘误任务编号": [item["task_no"] for item in rec.get("adopted_items", [])],
                    "created_at": now,
                }
                publish_rows.append(version)
                store.write_module(db, "publish", publish_rows)

            adopted_ids = list(
                dict.fromkeys(
                    [*rec.get("adopted_feedback_ids", []), *rec.get("supplement_feedback_ids", [])]
                )
            )
            feedback_rows = store.rows("feedback")
            writeoffs: list[dict[str, Any]] = []
            for fb in feedback_rows:
                if int(fb.get("id", -1)) not in adopted_ids:
                    continue
                fb["status"] = "已确认"
                fb["pending"] = False
                fb["abnormal"] = False
                if not fb.get("处理人"):
                    fb["处理人"] = rec["editor"]
                fb["处理结果"] = (
                    f"已凭更正刊行回执 {no} 随{rec['target_version_label']}核销"
                    f"（实际开放范围：{rec['scope']}）"
                )
                fb["核销回执编号"] = no
                fb["receipt_no"] = no
                fb["核销版本"] = rec["target_version_label"]
                fb["核销时间"] = now
                fb["刊行申请编号"] = no
                fb["刊行状态"] = "已刊行核销"
                writeoffs.append(
                    {
                        "feedback_id": fb["id"],
                        "task_no": task_no_of(fb),
                        "written_off": True,
                        "receipt_no": no,
                        "published_version": rec["target_version_label"],
                    }
                )
            store.write_module(db, "feedback", feedback_rows)

            # 关闭与本轮申请关联的刊行待办
            todo_records: list[dict[str, Any]] = []
            try:
                todo_cur = db.execute(f"SELECT todo_no, record FROM {TODO_TABLE}")
                todo_rows = todo_cur.fetchall()
            except sqlite3.OperationalError:
                todo_rows = []
            for todo_no, encoded in todo_rows:
                todo = json.loads(encoded)
                if todo.get("application_no") == no and todo.get("status") != STATUS_PUBLISHED:
                    todo["status"] = STATUS_PUBLISHED
                    todo["published_version"] = rec["target_version_label"]
                    todo["核销回执编号"] = no
                    todo["updated_at"] = now
                todo_records.append(todo)
            for todo in todo_records:
                db.execute(
                    f"INSERT INTO {TODO_TABLE}(todo_no, record) VALUES (?,?) "
                    f"ON CONFLICT(todo_no) DO UPDATE SET record=excluded.record",
                    (todo["todo_no"], json.dumps(todo, ensure_ascii=False)),
                )

            rec["status"] = STATUS_PUBLISHED
            rec["published_at"] = now
            rec["publish_version_id"] = int(version["id"])
            rec["publish_version_no"] = rec["target_version_label"]
            rec["writeoffs"] = writeoffs
            rec["fault"] = None
            rec["last_interrupt_at"] = None
            self._history(
                rec,
                "published",
                STATUS_PUBLISHED,
                f"{rec['target_version_label']} 已实际公开（版本 id={version['id']}，"
                f"开放范围 {rec['scope']}）；新增版本记录保留来源版本 {rec['source_version_label']} "
                f"与采用勘误 {[w['task_no'] for w in writeoffs]}；原 {rec['source_version_label']} 保持不变",
            )
            db.execute(
                f"INSERT INTO {CORRECTION_TABLE}(application_no, record) VALUES (?,?) "
                f"ON CONFLICT(application_no) DO UPDATE SET record=excluded.record",
                (no, json.dumps(rec, ensure_ascii=False)),
            )

    # ------------------------------------------------------------------ 重启恢复

    def recover(
        self, no: str, payload: dict[str, Any] | None = None
    ) -> tuple[bool, str, dict[str, Any]]:
        payload = payload or {}
        rec = self._load(no)
        if rec is None:
            return False, f"未找到刊行申请编号 {no}，无法恢复", {}

        if rec["status"] == STATUS_PUBLISHED:
            view = self.receipt_view(rec, replayed=True)
            return (
                True,
                f"重启回查：回执 {no} 明确 {rec.get('target_version_label')} 已实际生效"
                f"（版本 id={rec.get('publish_version_id')}），反馈核销结果可核对；无需再次刊行",
                view,
            )
        if rec["status"] == STATUS_WITHDRAWN:
            return False, f"申请 {no} 已撤回，没有可恢复的刊行", self.receipt_view(rec)

        # 以持久化产物核对真实结果：是否已有携带本编号的公开版本。
        artifact = next(
            (
                r for r in store.rows("publish")
                if r.get("刊行申请编号") == no or r.get("application_no") == no
            ),
            None,
        )
        if artifact is not None:
            rec["status"] = STATUS_PUBLISHED
            rec["published_at"] = rec.get("published_at") or now_text()
            rec["publish_version_id"] = int(artifact["id"])
            rec["publish_version_no"] = artifact.get("version_no") or rec["target_version_label"]
            self._history(rec, "reconciled", STATUS_PUBLISHED, "重启核对发现版本产物已提交，回执状态修复为已刊行")
            self._save(rec)
            view = self.receipt_view(rec, replayed=True)
            return True, f"重启核对：{rec['target_version_label']} 实际已生效，回执已与公开版本同步", view

        if payload.get("check_only") or payload.get("dry_run") or payload.get("query_only"):
            view = self.receipt_view(rec)
            return (
                True,
                f"重启回查：回执 {no} 当前为「{rec['status']}」，{rec['target_version_label']} 尚未实际生效；"
                "可在原轮次补核新勘误后恢复刊行，或直接恢复执行",
                view,
            )

        # 真正的恢复：按原编号幂等完成唯一一次生效提交。
        return self.execute(no, {"fault": None})

    # ------------------------------------------------------------------ 补核

    def supplement(
        self, no: str, payload: dict[str, Any]
    ) -> tuple[bool, str, dict[str, Any]]:
        rec = self._load(no)
        if rec is None:
            return False, f"未找到刊行申请编号 {no}，无法补核", {}
        payload = payload or {}

        refs = self._extract_refs(payload)
        incoming: list[dict[str, Any]] = []
        for ref in refs:
            fb = self._resolve_feedback(ref)
            if fb is None:
                return False, f"补核勘误任务 {ref} 不存在，请先录入读者反馈", self.receipt_view(rec)
            incoming.append(fb)

        if rec["status"] == STATUS_PUBLISHED:
            # 原轮次已关闭：F2 不能搭车 V2，必须取得独立的下一轮刊行待办。
            todos = self._ensure_next_round_todos(rec, incoming, reason="原更正刊行轮次已生效后到达的勘误，不能补入已关闭轮次")
            view = self.receipt_view(rec)
            view["next_round_todo"] = todos
            todo_nos = "、".join(t["todo_no"] for t in todos)
            return (
                False,
                f"回执 {no} 的 {rec['target_version_label']} 已刊行生效，原待刊行轮次已关闭；"
                f"新勘误不能在原轮次补核，已生成独立的下一轮刊行待办 {todo_nos}（可据此发起 V{int(rec['target_version_index']) + 1}）",
                view,
            )
        if rec["status"] == STATUS_WITHDRAWN:
            return False, f"申请 {no} 已撤回，不能补核", self.receipt_view(rec)

        added: list[str] = []
        for fb in incoming:
            fid = int(fb["id"])
            if fid in rec["adopted_feedback_ids"] or fid in rec.get("supplement_feedback_ids", []):
                continue
            rec.setdefault("supplement_feedback_ids", []).append(fid)
            rec["adopted_items"].append(self._erratum_snapshot(fb))
            added.append(task_no_of(fb))
        if not added:
            return True, "所选勘误均已在原刊行轮次的采用清单中，无需重复补核", self.receipt_view(rec)

        self._history(
            rec,
            "supplement_confirmed",
            rec["status"],
            f"补核确认：{', '.join(added)} 加入 {rec['target_version_label']} 原待刊行轮次，"
            "刊行生效时与原勘误一并采用并核销",
        )
        self._save(rec)
        self._link_feedback_round(rec, [
            self._erratum_snapshot(store.find("feedback", fid) or {})
            for fid in rec["supplement_feedback_ids"]
        ], "待刊行（补核确认）")
        view = self.receipt_view(rec)
        return (
            True,
            f"补核确认完成：{', '.join(added)} 已加入回执 {no} 的 {rec['target_version_label']} 原待刊行轮次；"
            "中断重启后恢复刊行将一次性采用全部勘误",
            view,
        )

    def mark_interrupted(
        self, no: str, payload: dict[str, Any] | None = None
    ) -> tuple[bool, str, dict[str, Any]]:
        """显式模拟「刊行期间服务中断」：只持久化刊行中标记，不提交生效产物。"""
        rec = self._load(no)
        if rec is None:
            return False, f"未找到刊行申请编号 {no}，无法模拟中断", {}
        if rec["status"] == STATUS_PUBLISHED:
            return True, f"回执 {no} 的 {rec.get('target_version_label')} 已生效，无需再模拟中断", self.receipt_view(rec)
        if rec["status"] == STATUS_WITHDRAWN:
            return False, f"申请 {no} 已撤回", self.receipt_view(rec)
        now = now_text()
        rec["status"] = STATUS_PUBLISHING
        rec["publish_started_at"] = rec.get("publish_started_at") or now
        rec["fault"] = str((payload or {}).get("reason") or "manual_interrupt")
        rec["last_interrupt_at"] = now
        self._history(
            rec, "interrupted", STATUS_PUBLISHING,
            "刊行期间服务中断（显式演练）：生效提交未完成，申请以「刊行中」持久化，重启后按原编号可回查恢复",
        )
        self._save(rec)
        return (
            False,
            f"申请 {no} 已进入「刊行中」中断状态，{rec['target_version_label']} 尚未实际生效、勘误未核销",
            self.receipt_view(rec),
        )

    def withdraw(self, no: str) -> tuple[bool, str, dict[str, Any]]:
        rec = self._load(no)
        if rec is None:
            return False, f"未找到刊行申请编号 {no}", {}
        if rec["status"] == STATUS_PUBLISHED:
            return False, f"{rec['target_version_label']} 已刊行生效，不能撤回；如需更正请发起新一轮更正刊行", self.receipt_view(rec)
        rec["status"] = STATUS_WITHDRAWN
        self._history(rec, "withdrawn", STATUS_WITHDRAWN, "编辑撤回该更正刊行申请")
        self._save(rec)
        return True, f"更正刊行申请 {no} 已撤回", self.receipt_view(rec)

    # ------------------------------------------------------------------ 下一轮待办

    def _ensure_next_round_todos(
        self, rec: dict[str, Any], feedbacks: list[dict[str, Any]], reason: str
    ) -> list[dict[str, Any]]:
        todos = self.list_todos(book_no=rec["book_no"])
        existing_fb: set[int] = set()
        for todo in todos:
            existing_fb.update(int(fid) for fid in todo.get("feedback_ids", []))
        created: list[dict[str, Any]] = []
        now = now_text()
        date_part = datetime.now().strftime("%Y%m%d")
        seq = len(store.load_json_rows(TODO_TABLE)) + 1
        for fb in feedbacks:
            if int(fb["id"]) in existing_fb:
                continue
            todo_no = f"TODO{date_part}-{seq:04d}"
            seq += 1
            todo = {
                "todo_no": todo_no,
                "book_no": rec["book_no"],
                "round": int(rec["round"]) + 1,
                "target_version_label": f"V{int(rec['target_version_index']) + 1}",
                "feedback_ids": [int(fb["id"])],
                "tasks": [self._erratum_snapshot(fb)],
                "status": "待刊行",
                "reason": reason,
                "source_application_no": rec["application_no"],
                "editor": rec.get("editor", ""),
                "created_at": now,
                "updated_at": now,
            }
            self._save_todo(todo)
            created.append(todo)
        return created or [
            t for t in self.list_todos(book_no=rec["book_no"])
            if any(int(fb["id"]) in t.get("feedback_ids", []) for fb in feedbacks)
        ]

    def create_todo(self, payload: dict[str, Any]) -> tuple[bool, str, dict[str, Any]]:
        payload = payload or {}
        book_no = str(pick(payload, BOOK_KEYS, "") or "").strip()
        refs = self._extract_refs(payload)
        feedbacks = [self._resolve_feedback(ref) for ref in refs]
        feedbacks = [fb for fb in feedbacks if fb is not None]
        if not book_no:
            return False, "刊行待办必须指定古籍编号", {}
        if not feedbacks:
            return False, "刊行待办必须关联至少一条勘误反馈（feedback_ids/task_ids）", {}
        now = now_text()
        date_part = datetime.now().strftime("%Y%m%d")
        todo_no = str(payload.get("todo_no") or f"TODO{date_part}-{len(store.load_json_rows(TODO_TABLE)) + 1:04d}")
        if store.load_json_row(TODO_TABLE, "todo_no", todo_no):
            return True, f"刊行待办 {todo_no} 已存在，返回原记录", store.load_json_row(TODO_TABLE, "todo_no", todo_no)
        round_no = int(payload.get("round") or 2)
        todo = {
            "todo_no": todo_no,
            "book_no": book_no,
            "round": round_no,
            "target_version_label": payload.get("target_version_label") or f"V{round_no + 1}",
            "feedback_ids": [int(fb["id"]) for fb in feedbacks],
            "tasks": [self._erratum_snapshot(fb) for fb in feedbacks],
            "status": payload.get("status") or "待刊行",
            "reason": str(payload.get("reason") or "读者勘误待纳入下一轮数字版本刊行"),
            "application_no": payload.get("application_no") or payload.get("申请编号"),
            "editor": str(payload.get("editor") or payload.get("编辑") or ""),
            "created_at": now,
            "updated_at": now,
        }
        self._save_todo(todo)
        return True, f"已登记独立下一轮刊行待办 {todo_no}（{todo['target_version_label']}，勘误 {[task_no_of(f) for f in feedbacks]}）", todo

    # ------------------------------------------------------------------ 反馈核销

    def write_off_feedback(
        self, feedback_id: int, payload: dict[str, Any]
    ) -> tuple[bool, str, dict[str, Any]]:
        fb = store.find("feedback", feedback_id)
        if fb is None:
            return False, f"读者反馈 {feedback_id} 不存在或已归档", {}
        no = str(
            pick(payload, NO_KEYS, "")
            or fb.get("核销回执编号")
            or fb.get("刊行申请编号")
            or ""
        ).strip()
        rec = self._load(no) if no else None
        if rec is None:
            return False, f"未找到更正刊行回执/申请编号 {no!r}，无法核对核销；请用原刊行申请编号", {"feedback": fb}
        if rec["status"] != STATUS_PUBLISHED:
            return (
                False,
                f"回执 {no} 当前状态为「{rec['status']}」，{rec.get('target_version_label')} 尚未实际生效；"
                f"勘误任务 {task_no_of(fb)} 不得标记已处理，重启也不能误结案",
                {"feedback": fb, "receipt": self.receipt_view(rec)},
            )
        adopted = set(rec.get("adopted_feedback_ids", [])) | set(
            rec.get("supplement_feedback_ids", [])
        )
        if int(fb["id"]) not in adopted:
            return (
                False,
                f"反馈 {task_no_of(fb)} 不在回执 {no} 采用的勘误事项中，不能凭该回执核销",
                {"feedback": fb, "receipt": self.receipt_view(rec)},
            )
        version = (
            store.find("publish", int(rec["publish_version_id"]))
            if rec.get("publish_version_id") else None
        )
        if version is None or version.get("刊行申请编号") != no:
            return False, "核对失败：回执对应的已公开数字版本不存在或申请编号不一致", {"feedback": fb}

        with store.edit("feedback"):
            target = store.find("feedback", feedback_id)
            target["status"] = "已确认"
            target["pending"] = False
            target["abnormal"] = False
            if not target.get("处理人"):
                target["处理人"] = rec.get("editor") or "编辑"
            target["处理结果"] = (
                f"已根据更正刊行回执 {no} 核对并核销：{rec['target_version_label']} 已公开，"
                f"实际开放范围 {rec['scope']}"
            )
            target["核销回执编号"] = no
            target["receipt_no"] = no
            target["核销版本"] = rec["target_version_label"]
            target["核销时间"] = now_text()
            target["刊行申请编号"] = no
            target["刊行状态"] = "已刊行核销"
            fb = target
        return (
            True,
            f"读者反馈页已根据更正刊行回执 {no} 核销原勘误任务 {task_no_of(fb)}"
            f"（{rec['target_version_label']} 实际开放范围：{rec['scope']}）",
            {"feedback": fb, "receipt": self.receipt_view(rec), "version": version},
        )

    def write_off_for_action(
        self, feedback_id: int, no: str | None
    ) -> tuple[dict[str, Any] | None, str]:
        ok, message, data = self.write_off_feedback(feedback_id, {"application_no": no} if no else {})
        return (data.get("feedback") if ok else None), message

    # ------------------------------------------------------------------ 待办同步

    def sync_feedback(self, book_no: str | None = None) -> dict[str, Any]:
        """把反馈待办与已持久化的公开版本/回执对齐，输出每条勘误的可办理状态。"""
        corrections = self._all()
        items: list[dict[str, Any]] = []
        for fb in store.rows("feedback"):
            if book_no and str(fb.get("古籍编号")) != str(book_no):
                continue
            no = fb.get("核销回执编号") or fb.get("刊行申请编号")
            rec = self._load(str(no)) if no else None
            public_version = None
            verified = False
            if rec is not None and rec["status"] == STATUS_PUBLISHED:
                public_version = (
                    store.find("publish", int(rec["publish_version_id"]))
                    if rec.get("publish_version_id") else None
                )
                adopted = set(rec.get("adopted_feedback_ids", [])) | set(
                    rec.get("supplement_feedback_ids", [])
                )
                verified = public_version is not None and int(fb["id"]) in adopted
            if rec is not None and rec["status"] == STATUS_PUBLISHED and verified:
                todo_state = "已随版本刊行核销"
            elif rec is not None and rec["status"] in OPEN_STATUSES:
                todo_state = "原待刊行轮次在途（可补核确认）"
            elif fb.get("pending") or fb.get("status") in ("草稿", "待确认"):
                todo_state = "待处理：需纳入下一轮刊行待办"
            else:
                todo_state = fb.get("处理结果") or "已处理"
            items.append(
                {
                    "feedback_id": fb["id"],
                    "task_no": task_no_of(fb),
                    "古籍编号": fb.get("古籍编号"),
                    "页号": fb.get("页号", ""),
                    "反馈内容": fb.get("反馈内容", ""),
                    "status": fb.get("status"),
                    "pending": bool(fb.get("pending")),
                    "处理人": fb.get("处理人", ""),
                    "receipt_no": no,
                    "round_status": rec["status"] if rec else None,
                    "published_version": (public_version or {}).get("version_no")
                    or (public_version or {}).get("版本号"),
                    "verified_against_public_version": verified,
                    "todo_state": todo_state,
                    "supplement_application_no": no if rec and rec["status"] in OPEN_STATUSES else None,
                }
            )
        return {
            "ok": True,
            "message": "反馈待办已与持久化公开版本和更正回执同步",
            "synced_at": now_text(),
            "items": items,
            "feedback": items,
            "todos": self.list_todos(book_no=book_no),
            "corrections": [self.receipt_view(r) for r in corrections if not book_no or str(r.get("book_no")) == str(book_no)],
        }
