"""回收交接接口：回收处置单的查询、登记和接手/归档动作。

处置单不是独立业务模块，但需要一套自己的路由，所以单独注册在通用资源路由之前，
避免 /api/recovery_handover 被 /api/{module} 抢先匹配。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.schemas import ActionPayload, ActionResult, EntryPayload, PageResult
from app.services import recovery_handover as handover
from app.services.recovery_handover import RecoveryHandoverService
from app.store import store

router = APIRouter(prefix="/api/recovery_handover", tags=["回收交接"])
service = RecoveryHandoverService()


@router.get("", response_model=PageResult[dict])
def list_handovers(
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
    equipment: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=200),
) -> PageResult[dict]:
    filters = {"设备编号": equipment} if equipment else {}
    items, total = service.list_entries(
        filters=filters, keyword=keyword, status=status, page=page, size=size)
    return PageResult(items=items, total=total, page=page, size=size)


@router.get("/by-receipt/{receipt}", response_model=dict)
def get_by_receipt(receipt: str) -> dict[str, Any]:
    row = handover.find_by_receipt(receipt)
    if row is None:
        raise HTTPException(status_code=404, detail=f"回执 {receipt} 没有对应的回收处置单")
    return handover.handover_view(row)


@router.get("/{handover_id}", response_model=dict)
def get_handover(handover_id: int) -> dict[str, Any]:
    row = handover.find_handover(handover_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"回收处置单 {handover_id} 不存在")
    return handover.handover_view(row)


@router.post("", response_model=ActionResult)
def create_handover(payload: EntryPayload) -> ActionResult:
    """按设备发起回收交接；同一设备重复提交只续用原单。"""
    values = payload.values
    equipment_no = str(values.get("设备编号") or "").strip()
    if not equipment_no:
        return ActionResult(ok=False, message="缺少必填字段：设备编号")
    candidates = [
        row for row in store.rows("equipment_deploy")
        if str(row.get("设备编号") or "").strip() == equipment_no
    ]
    if not candidates:
        return ActionResult(ok=False, message=f"设备 {equipment_no} 不存在")
    recoverable = [
        row for row in candidates if row.get("status") in handover.RECOVERABLE_STATUSES
    ]
    equipment = (recoverable or candidates)[-1]
    row, error, reused = handover.create_for_equipment(
        equipment,
        operator=str(values.get("交接人") or "").strip(),
        receiver=str(values.get("接手人") or "").strip(),
        calibration_id=str(values.get("校准编号") or "").strip(),
        remark=str(values.get("备注说明") or payload.remark or "").strip(),
    )
    if row is None:
        return ActionResult(ok=False, message=error)
    message = (
        f"设备 {equipment_no} 已有回收处置单 {row.get('处置单号')}，本次为重复提交"
        if reused
        else f"回收处置单 {row.get('处置单号')} 已生成，等待接手人接手"
    )
    return ActionResult(ok=True, message=message, entry=handover.handover_view(row))


@router.post("/{handover_id}/actions", response_model=ActionResult)
def run_action(handover_id: int, payload: ActionPayload) -> ActionResult:
    entry, message = service.run_action(
        handover_id, payload.action.strip(), values=payload.values)
    return ActionResult(ok=entry is not None, message=message, entry=entry)
