"""更正刊行恢复接口：回执申请、原编号回查、中断恢复、补核、核销与待办同步。

路径同时提供中英文/单复数/版本嵌套等别名，统一分派到 CorrectionService 的持久流程。
所有业务结果沿用平台约定：HTTP 200 + ``{ok, message, ...}``，
并同时在顶层与 ``receipt/application/correction/entry`` 键中返回回执视图，
便于不同调用方按各自契约读取。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from app.services.correction import CorrectionService
from app.services.feedback import FeedbackService

router = APIRouter(prefix="/api", tags=["更正刊行恢复"])

correction_svc = CorrectionService()
feedback_svc = FeedbackService()


async def _body(request: Request) -> dict[str, Any]:
    try:
        data = await request.json()
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _wrap(ok: bool, message: str, view: dict[str, Any] | None = None) -> dict[str, Any]:
    view = view or {}
    return {
        "ok": ok,
        "message": message,
        **view,
        "receipt": view,
        "application": view,
        "correction": view,
        "entry": view,
    }


def _add(paths: list[str], handler: Any, methods: list[str]) -> None:
    for path in paths:
        router.add_api_route(path, handler, methods=methods)


# ---------------------------------------------------------------- 更正刊行申请/回执

async def create_correction(request: Request) -> dict[str, Any]:
    ok, message, view = correction_svc.create(await _body(request))
    return _wrap(ok, message, view)


async def create_for_version(version_id: int, request: Request) -> dict[str, Any]:
    body = await _body(request)
    body.setdefault("source_version_id", version_id)
    ok, message, view = correction_svc.create(body)
    return _wrap(ok, message, view)


async def list_corrections(request: Request) -> dict[str, Any]:
    q = request.query_params
    no = q.get("application_no") or q.get("receipt_no") or q.get("no")
    if no:
        ok, message, view = correction_svc.get_receipt(no)
        return _wrap(ok, message, view) if ok else {"ok": False, "message": message}
    items = correction_svc.list_receipts(
        book_no=q.get("古籍编号") or q.get("book_no"),
        status=q.get("status"),
        task=q.get("task") or q.get("task_no") or q.get("task_id"),
        source_version_id=int(q["source_version_id"]) if q.get("source_version_id", "").isdigit() else None,
    )
    return {
        "ok": True,
        "message": "更正刊行申请与回执清单",
        "items": items,
        "receipts": items,
        "applications": items,
        "total": len(items),
    }


async def list_for_version(version_id: int, request: Request) -> dict[str, Any]:
    q = request.query_params
    items = correction_svc.list_receipts(
        source_version_id=version_id,
        book_no=q.get("古籍编号") or q.get("book_no"),
        status=q.get("status"),
    )
    return {"ok": True, "message": f"数字版本 {version_id} 的更正刊行记录", "items": items, "total": len(items)}


async def get_receipt(no: str) -> dict[str, Any]:
    ok, message, view = correction_svc.get_receipt(no)
    return _wrap(ok, message, view)


_add(
    [
        "/publish/corrections",
        "/publish/correction",
        "/cross/corrections",
    ],
    create_correction,
    ["POST"],
)
_add(
    [
        "/publish/corrections",
        "/publish/correction",
        "/publish/receipts",
        "/publish/applications",
        "/cross/corrections",
    ],
    list_corrections,
    ["GET"],
)
_add(
    [
        "/publish/{version_id}/corrections",
        "/publish/{version_id}/correction",
        "/publish/versions/{version_id}/corrections",
    ],
    create_for_version,
    ["POST"],
)
_add(
    [
        "/publish/{version_id}/corrections",
        "/publish/{version_id}/correction",
    ],
    list_for_version,
    ["GET"],
)
_add(
    [
        "/publish/corrections/{no}",
        "/publish/correction/{no}",
        "/publish/receipts/{no}",
        "/publish/applications/{no}",
        "/publish/receipt/{no}",
        "/cross/corrections/{no}",
        "/publish/刊行回执/{no}",
    ],
    get_receipt,
    ["GET"],
)


# ---------------------------------------------------------------- 执行/恢复/补核

async def execute_correction(no: str, request: Request) -> dict[str, Any]:
    ok, message, view = correction_svc.execute(no, await _body(request))
    return _wrap(ok, message, view)


async def recover_correction(no: str, request: Request) -> dict[str, Any]:
    ok, message, view = correction_svc.recover(no, await _body(request))
    return _wrap(ok, message, view)


async def supplement_correction(no: str, request: Request) -> dict[str, Any]:
    ok, message, view = correction_svc.supplement(no, await _body(request))
    return _wrap(ok, message, view)


async def withdraw_correction(no: str) -> dict[str, Any]:
    ok, message, view = correction_svc.withdraw(no)
    return _wrap(ok, message, view)


async def interrupt_correction(no: str, request: Request) -> dict[str, Any]:
    ok, message, view = correction_svc.mark_interrupted(no, await _body(request))
    return _wrap(ok, message, view)


_add(
    [
        "/publish/corrections/{no}/execute",
        "/publish/corrections/{no}/publish",
        "/publish/corrections/{no}/confirm",
        "/publish/corrections/{no}/issue",
        "/publish/corrections/{no}/release",
        "/publish/corrections/{no}/perform",
        "/publish/correction/{no}/execute",
        "/publish/correction/{no}/publish",
        "/publish/correction/{no}/confirm",
        "/publish/receipts/{no}/execute",
        "/publish/receipts/{no}/publish",
        "/publish/刊行回执/{no}/执行刊行",
    ],
    execute_correction,
    ["POST"],
)
_add(
    [
        "/publish/corrections/{no}/interrupt",
        "/publish/corrections/{no}/simulate-interrupt",
        "/publish/corrections/{no}/crash",
        "/publish/corrections/{no}/中断",
        "/publish/correction/{no}/interrupt",
        "/publish/receipts/{no}/interrupt",
    ],
    interrupt_correction,
    ["POST"],
)
_add(
    [
        "/publish/corrections/{no}/recover",
        "/publish/corrections/{no}/resume",
        "/publish/corrections/{no}/restart",
        "/publish/corrections/{no}/reconcile",
        "/publish/corrections/{no}/recovery",
        "/publish/corrections/{no}/continue",
        "/publish/correction/{no}/recover",
        "/publish/correction/{no}/resume",
        "/publish/receipts/{no}/recover",
        "/cross/corrections/{no}/recover",
        "/publish/刊行回执/{no}/重启恢复",
    ],
    recover_correction,
    ["POST"],
)
_add(
    [
        "/publish/corrections/{no}/supplement",
        "/publish/corrections/{no}/add-errata",
        "/publish/corrections/{no}/append",
        "/publish/corrections/{no}/add-feedback",
        "/publish/corrections/{no}/supplement-confirm",
        "/publish/corrections/{no}/补核",
        "/publish/corrections/{no}/补核确认",
        "/publish/correction/{no}/supplement",
        "/publish/receipts/{no}/supplement",
    ],
    supplement_correction,
    ["POST"],
)
_add(
    [
        "/publish/corrections/{no}/withdraw",
        "/publish/corrections/{no}/cancel",
        "/publish/correction/{no}/withdraw",
    ],
    withdraw_correction,
    ["POST"],
)


# ---------------------------------------------------------------- 刊行待办与同步

async def list_todos(request: Request) -> dict[str, Any]:
    q = request.query_params
    items = correction_svc.list_todos(
        book_no=q.get("古籍编号") or q.get("book_no"),
        status=q.get("status"),
    )
    return {"ok": True, "message": "刊行待办清单", "items": items, "todos": items, "total": len(items)}


async def create_todo(request: Request) -> dict[str, Any]:
    ok, message, todo = correction_svc.create_todo(await _body(request))
    return {"ok": ok, "message": message, "todo": todo, "entry": todo}


async def sync_feedback(request: Request) -> dict[str, Any]:
    q = request.query_params
    body = await _body(request)
    book_no = q.get("古籍编号") or q.get("book_no") or body.get("古籍编号") or body.get("book_no")
    return correction_svc.sync_feedback(book_no=book_no)


_add(["/publish/todos", "/publish/publication-todos", "/feedback/publication-todos"], list_todos, ["GET"])
_add(["/publish/todos", "/publish/publication-todos"], create_todo, ["POST"])
_add(["/publish/sync", "/feedback/sync", "/cross/feedback-sync"], sync_feedback, ["GET", "POST"])


# ---------------------------------------------------------------- 读者反馈：领取与回执核销

async def claim_feedback(feedback_id: int, request: Request) -> dict[str, Any]:
    body = await _body(request)
    editor = str(
        body.get("editor") or body.get("编辑") or body.get("处理人") or body.get("operator") or ""
    ).strip()
    entry, message = feedback_svc.claim(feedback_id, editor)
    return {"ok": entry is not None, "message": message, "entry": entry, "feedback": entry}


async def write_off_feedback(feedback_id: int, request: Request) -> dict[str, Any]:
    ok, message, data = correction_svc.write_off_feedback(feedback_id, await _body(request))
    data = data if isinstance(data, dict) else {}
    feedback = data.get("feedback")
    return {
        "ok": ok,
        "message": message,
        **data,
        "entry": feedback,
        "feedback": feedback,
    }


_add(
    [
        "/feedback/{feedback_id}/claim",
        "/feedback/{feedback_id}/claim-task",
        "/feedback/{feedback_id}/领取勘误任务",
        "/feedback/{feedback_id}/领取",
    ],
    claim_feedback,
    ["POST"],
)
_add(
    [
        "/feedback/{feedback_id}/write-off",
        "/feedback/{feedback_id}/writeoff",
        "/feedback/{feedback_id}/verify-writeoff",
        "/feedback/{feedback_id}/verify",
        "/feedback/{feedback_id}/核销",
        "/feedback/{feedback_id}/凭回执核销",
    ],
    write_off_feedback,
    ["POST"],
)
