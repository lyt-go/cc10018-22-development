"""数据校准领域服务：用回收处置单识别在办仪器项目，确认时记录是否已移交。

回收交接期间，同一台仪器的校准会因为「回收处置单」被识别为在办：
尚未提交、已提交待确认、不合格、已确认分别交接，不能跳级直接标成确认结果。
确认结果时若该设备正有回收处置单，就在校准记录上记录「已移交」，
部署页据此办理当前归档。
"""
from __future__ import annotations

from typing import Any

from app.services import recovery_handover as handover
from app.services.base import BaseModuleService
from app.store import store

class DataCalibrationService(BaseModuleService):
    MODULE = "data_calibration"
    ENTITY = "校准记录"
    OPERATION_TERM = "执行校准"
    LIST_FIELDS = ["仪器编号", "校准项目", "标准值", "实测值", "偏差分析", "校准人", "校准日期", "备注说明"]
    REQUIRED_FIELDS = ["仪器编号", "校准项目", "标准值"]
    STATUS_ORDER = ["待校准", "已校准", "已确认", "不合格"]
    ACTION_RULES = {"执行校准": "已校准", "确认结果": "已确认", "标记不合格": "不合格"}
    NEGATIVE_ACTIONS = ["标记不合格"]

    def list_entries(self, **kwargs: Any) -> tuple[list[dict[str, Any]], int]:
        rows, total = super().list_entries(**kwargs)
        return [self._with_handover(row) for row in rows], total

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        row = super().get_entry(entry_id)
        return self._with_handover(row) if row is not None else None

    def _with_handover(self, row: dict[str, Any]) -> dict[str, Any]:
        view = dict(row)
        equipment_no = str(row.get("仪器编号") or "")
        open_row = handover.open_handover_for(equipment_no)
        if open_row is not None and str(open_row.get("校准编号")) == str(row.get("id")):
            # 校准自己的交接分类跟随校准状态；处置单状态另列，收机人两头都能看。
            view["回收处置单号"] = open_row.get("处置单号")
            view["回收处置单状态"] = open_row.get("status")
            view["回收交接状态"] = handover.calibration_handover_state(row)
            view["在办识别"] = "回收处置单在办"
            view["归档判断"] = handover.readiness(open_row)
        else:
            archived = [
                item for item in handover.handovers_for_equipment(equipment_no)
                if item.get("status") == handover.ARCHIVED
                and str(item.get("校准编号")) == str(row.get("id"))
            ]
            detail = archived[-1] if archived else None
            view["回收处置单号"] = detail.get("处置单号", "") if detail else ""
            view["回收处置单状态"] = detail.get("status", "") if detail else ""
            view["回收交接状态"] = (
                handover.calibration_handover_state(row) if detail else ""
            )
            view["在办识别"] = "回收处置单已归档" if detail else ""
            view["归档判断"] = None
        view["是否已移交"] = bool(row.get("已移交"))
        return view

    def create_entry_result(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        entry, missing = self.create_entry(values)
        if entry is None:
            return None, f"缺少必填字段：{'、'.join(missing)}"
        entry["已移交"] = False
        entry["回收处置单号"] = ""
        entry["回收交接状态"] = ""
        return entry, ""

    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        if action == "执行校准":
            if entry.get("status") not in ("待校准", "不合格"):
                return None, (
                    f"当前状态为「{entry.get('status')}」，"
                    "只有待校准或不合格记录可以重新执行校准"
                )
            self._apply_values(entry, values or {})
            entry["status"] = "已校准"
            entry["pending"] = True
            entry["abnormal"] = False
            hold = handover.on_calibration_submitted(entry, "校准结果提交与回收交接同时到达")
            if hold is not None:
                return entry, self._hold_message(hold)
            return entry, "校准记录已执行校准，等待确认结果"

        if action == "确认结果":
            if entry.get("status") == "已确认":
                return None, "该校准已确认，不能重复确认"
            if entry.get("status") == "待校准":
                return None, (
                    "校准尚未提交，不能直接标成已确认结果；"
                    "请先执行校准并提交实测值"
                )
            if entry.get("status") == "不合格":
                return None, "不合格校准不能跳级标成确认结果，须重新校准后再确认"
            # 已校准：允许确认。
            entry["status"] = "已确认"
            entry["pending"] = False
            entry["abnormal"] = False
            self._apply_values(entry, values or {})
            self._mark_handover(entry, "确认即移交")
            return entry, "校准结果已确认"

        if action == "标记不合格":
            if entry.get("status") == "已确认":
                return None, "已确认的校准结果不能改判为不合格"
            if entry.get("status") == "待校准":
                return None, "校准尚未提交，不能直接标记不合格"
            entry["status"] = "不合格"
            entry["pending"] = False
            entry["abnormal"] = True
            self._apply_values(entry, values or {})
            self._mark_handover(entry, "不合格待交接")
            return entry, "校准已标记不合格"

        return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

    def _apply_values(self, entry: dict[str, Any], values: dict[str, Any]) -> None:
        for field in ("实测值", "偏差分析", "校准人", "校准日期", "备注说明"):
            value = str(values.get(field) or "").strip()
            if value:
                entry[field] = value

    def _mark_handover(self, entry: dict[str, Any], conclusion: str) -> None:
        equipment_no = str(entry.get("仪器编号") or "")
        hold = handover.open_handover_for(equipment_no)
        if hold is None or str(hold.get("校准编号")) != str(entry.get("id")):
            entry["已移交"] = False
            return
        entry["已移交"] = True
        entry["移交时间"] = "2026-11-29"
        entry["移交结论"] = conclusion
        entry["回收处置单号"] = hold.get("处置单号")
        entry["回收交接状态"] = "已确认结果，待部署页归档"
        hold["校准交接状态"] = handover.calibration_handover_state(entry)
        hold["确认即移交"] = True
        hold["校准已移交"] = True

    def _hold_message(self, hold: dict[str, Any]) -> str:
        return (
            f"校准已提交，但与回收处置单 {hold.get('处置单号')} 的交接同时到达，"
            f"回执 {hold.get('回执编号')} 暂扣一次；"
            "请接手人在处置单页面按同一回执编号重发后再办理归档"
        )

    def domain_snapshot(self) -> dict[str, Any]:
        snapshot = super().domain_snapshot()
        rows = store.rows(self.MODULE)
        snapshot["transferred"] = sum(1 for row in rows if row.get("已移交"))
        snapshot["handover_open"] = sum(
            1 for row in rows
            if handover.open_handover_for(str(row.get("仪器编号") or "")) is not None
        )
        return snapshot


__all__ = ["DataCalibrationService"]
