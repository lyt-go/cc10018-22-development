"""设备部署领域服务：部署、运行与回收交接的入口都收在这里。

设备回收不再直接把记录改成「已回收」：回收动作生成一张回收处置单，
设备记录进入「交接中」，等接手人结清校准后才归档为「已回收」。
已归档的部署记录不能重新运行，重新部署必须新登记一条设备记录。
"""
from __future__ import annotations

from typing import Any

from app.services import recovery_handover as handover
from app.services.base import BaseModuleService
from app.store import store


class EquipmentDeployService(BaseModuleService):
    MODULE = "equipment_deploy"
    ENTITY = "设备记录"
    OPERATION_TERM = "确认部署"
    LIST_FIELDS = ["设备编号", "设备类型", "部署站点", "部署深度", "回收日期", "负责人", "设备状态", "备注说明"]
    REQUIRED_FIELDS = ["设备编号", "设备类型", "部署站点"]
    # 「回收交接中」是已确认回收、但接手人尚未结清归档的状态：
    # 此时设备不再算运行中，也不会与同一份回收的未决责任并存。
    STATUS_ORDER = ["待部署", "已部署", "运行中", "回收交接中", "已回收"]
    ACTION_RULES = {"确认部署": "已部署", "标记运行": "运行中", "回收设备": "已回收"}
    NEGATIVE_ACTIONS = []

    def list_entries(self, **kwargs: Any) -> tuple[list[dict[str, Any]], int]:
        rows, total = super().list_entries(**kwargs)
        return [self._with_handover(row) for row in rows], total

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        row = super().get_entry(entry_id)
        return self._with_handover(row) if row is not None else None

    def _with_handover(self, row: dict[str, Any]) -> dict[str, Any]:
        view = dict(row)
        equipment_no = str(row.get("设备编号") or "")
        open_row = handover.open_handover_for(equipment_no)
        archived = handover.archived_handover_for_record(int(row.get("id", 0)))
        detail = open_row or archived
        view["回收处置单号"] = detail.get("处置单号", "") if detail else ""
        view["回收处置单"] = view["回收处置单号"]
        view["回收交接状态"] = detail.get("status", "") if detail else ""
        view["回收处置单ID"] = detail.get("id") if detail else None
        if detail:
            view["校准编号"] = detail.get("校准编号", "")
            view["校准项目"] = detail.get("校准项目", "")
            view["校准交接状态"] = detail.get("校准交接状态", "")
            view["回执编号"] = detail.get("回执编号", "")
            view["接手人"] = detail.get("接手人", "")
            view["归档判断"] = handover.readiness(detail)
        else:
            view["归档判断"] = None
        return view

    def create_entry_result(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        """登记新部署记录；同一设备换新部署时必须另起记录。"""
        equipment_no = str(values.get("设备编号") or "").strip()
        if equipment_no and handover.open_handover_for(equipment_no) is not None:
            return None, (
                f"设备 {equipment_no} 仍有未归档的回收处置单，"
                "须先由接手人结清归档后再登记新的部署记录"
            )
        entry, missing = self.create_entry(values)
        if entry is None:
            return None, f"缺少必填字段：{'、'.join(missing)}"
        entry["回收交接状态"] = ""
        entry["回收处置单ID"] = None
        return entry, ""

    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        values = values or {}
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        if action == "回收设备":
            return self._recover(entry, values)

        if action == "确认部署":
            if entry.get("status") in ("已回收", "回收交接中"):
                return None, (
                    "该设备记录已回收归档，不能重新部署；"
                    "重新部署须新登记一条设备记录"
                )
            if entry.get("status") != "待部署":
                return None, f"只有待部署记录可以确认部署，当前为「{entry.get('status')}」"
            existing = handover.open_handover_for(str(entry.get("设备编号") or ""))
            if existing is not None:
                return None, f"设备仍有未归档的回收处置单 {existing.get('处置单号')}，不能重新部署"
            entry["status"] = "已部署"
            entry["设备状态"] = "已部署"
            entry["pending"] = True
            entry["abnormal"] = False
            return entry, "设备记录已确认部署"

        if action == "标记运行":
            if entry.get("status") not in ("已部署", "运行中"):
                return None, (
                    f"当前状态为「{entry.get('status')}」，"
                    "回收交接中、已回收或待部署的设备记录不能进入运行状态"
                )
            open_row = handover.open_handover_for(str(entry.get("设备编号") or ""))
            if open_row is not None:
                return None, (
                    f"设备回收处置单 {open_row.get('处置单号')} 尚未归档，"
                    "不能同时开放运行状态"
                )
            if handover.archived_handover_for_record(entry_id) is not None:
                return None, "该部署记录已完成回收归档，不能重新进入运行状态；请新登记部署记录"
            entry["status"] = "运行中"
            entry["设备状态"] = "运行中"
            entry["pending"] = False
            entry["abnormal"] = False
            return entry, "设备记录已标记运行"

        return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

    def _recover(
        self,
        entry: dict[str, Any],
        values: dict[str, Any],
    ) -> tuple[dict[str, Any] | None, str]:
        row, error, reused = handover.create_for_equipment(
            entry,
            operator=str(values.get("交接人") or "").strip(),
            receiver=str(values.get("接手人") or "").strip(),
            calibration_id=str(values.get("校准编号") or "").strip(),
            remark=str(values.get("备注说明") or "").strip(),
        )
        if row is None:
            return None, error
        entry["status"] = "回收交接中"
        entry["pending"] = True
        entry["设备状态"] = "回收交接中"
        entry["回收交接状态"] = row.get("status")
        entry["回收处置单"] = row.get("处置单号")
        entry["回收处置单号"] = row.get("处置单号")
        entry["回收处置单ID"] = row.get("id")
        if reused:
            return entry, (
                f"设备 {entry.get('设备编号')} 已有回收处置单 {row.get('处置单号')}，"
                "本次为重复提交，沿用原单"
            )
        return entry, f"回收处置单 {row.get('处置单号')} 已生成，等待接手人接手"

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        """新登记的部署记录默认是待部署，且不带上一轮的回收交接字段。"""
        values = dict(values)
        values.setdefault("设备状态", "待部署")
        values.setdefault("回收交接状态", "")
        entry, missing = super().create_entry(values)
        if entry is None:
            return entry, missing
        entry["回收交接状态"] = ""
        entry["回收处置单ID"] = None
        return entry, missing

    def domain_snapshot(self) -> dict[str, Any]:
        snapshot = super().domain_snapshot()
        rows = store.rows(self.MODULE)
        snapshot["handover_pending"] = sum(
            1 for row in rows if row.get("回收交接状态") and row.get("status") != "已回收")
        return snapshot
