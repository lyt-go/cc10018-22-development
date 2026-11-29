"""回收交接领域服务：把设备记录和在办校准打包成回收处置单，交接给接手人结清后归档。

设备回收不是把设备记录直接标成「已回收」，而是一张需要人接手的单据：

    待接手 ──接手──> 处理中 ──确认结清──> 已归档
                       └─校准未结清──> 待校准结清 ──接手──> 处理中

校准与回收同时提交时，回执先暂扣一次；接手人从处置单按同一回执编号重发，
再根据校准当前状态判断「可直接归档」还是「仍须确认」。

约束都在本服务里，路由层只做分派：

* 同一台设备只要还有未归档的处置单，再次回收只续用原单，不重复开单，
  接手人记录真实操作者。
* 已归档的设备回收不再开放原部署记录运行；重新部署必须新登记一条设备记录。
* 归档时把本轮校准事实（编号、项目、状态、实测值、偏差、校准人）留在处置单上，
  校准记录本身保持原状态。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store

HANDOVER = "recovery_handover"

WAITING = "待接手"
IN_PROGRESS = "处理中"
WAITING_CALIBRATION = "待校准结清"
ARCHIVED = "已归档"

# 校准交接分类：尚未提交、已提交待确认、不合格、已确认要分别交接。
CALIBRATION_HANDOVER = {
    "待校准": "未提交校准",
    "已校准": "已提交待确认",
    "不合格": "不合格结果",
    "已确认": "已确认结果",
}
# 可以发起回收的设备状态；已回收设备只能重新登记部署。
RECOVERABLE_STATUSES = ["已部署", "运行中"]

HANDOVER_FIELDS = [
    "处置单号", "设备编号", "设备类型", "部署站点", "原部署记录",
    "校准编号", "校准项目", "校准交接状态",
    "回执编号", "回执暂扣", "暂扣原因",
    "交接人", "接手人", "交接时间", "待接手时间",
    "接手结论", "确认结论", "确认时间",
    "校准已移交", "确认即移交", "处理结果", "备注说明",
    # 命中卸载的旧记录字段（例如已回收设备的历史部署记录），保留在详情里可查。
    "已确认校准状态", "已确认校准实测值", "已确认校准偏差",
    "已确认校准人", "已确认校准日期",
    "回执重发时间", "暂扣原因", "重复提交次数",
]


def _text(values: dict[str, Any] | None, key: str) -> str:
    return str((values or {}).get(key) or "").strip()


def handovers() -> list[dict[str, Any]]:
    return store.aux_rows(HANDOVER)


def find_handover(handover_id: int) -> dict[str, Any] | None:
    for row in handovers():
        if int(row.get("id", 0)) == int(handover_id):
            return row
    return None


def find_by_receipt(receipt: str) -> dict[str, Any] | None:
    if not receipt:
        return None
    for row in reversed(handovers()):
        if row.get("回执编号") == receipt:
            return row
    return None


def handovers_for_equipment(equipment_no: str) -> list[dict[str, Any]]:
    return [row for row in handovers() if row.get("设备编号") == equipment_no]


def open_handover_for(equipment_no: str) -> dict[str, Any] | None:
    """同一设备当前仍在流程中的处置单（未归档）。"""
    for row in reversed(handovers_for_equipment(equipment_no)):
        if row.get("status") != ARCHIVED:
            return row
    return None


def archived_handover_for_record(deploy_record_id: int) -> dict[str, Any] | None:
    for row in reversed(handovers()):
        if row.get("原部署记录") == deploy_record_id and row.get("status") == ARCHIVED:
            return row
    return None


def calibrations_for(equipment_no: str) -> list[dict[str, Any]]:
    return [
        row for row in store.rows("data_calibration")
        if str(row.get("仪器编号") or "").strip() == equipment_no
    ]


def calibrations_under_handover(equipment_no: str) -> list[dict[str, Any]]:
    """仍在回收处置单流程中的校准（对应「在办校准」）。"""
    handover = open_handover_for(equipment_no)
    if handover is None:
        return []
    calibration_id = handover.get("校准编号")
    rows = calibrations_for(equipment_no)
    if calibration_id in ("", None):
        return rows
    return [row for row in rows if str(row.get("id")) == str(calibration_id)]


def calibration_handover_state(row: dict[str, Any]) -> str:
    return CALIBRATION_HANDOVER.get(str(row.get("status")), str(row.get("status") or ""))


def calibration_note(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    status = str(row.get("status") or "")
    return {
        "校准编号": row.get("id"),
        "校准项目": row.get("校准项目", ""),
        "校准状态": status,
        "校准交接状态": calibration_handover_state(row),
        "是否已移交": bool(row.get("已移交")),
        "回收处置单号": row.get("回收处置单号", ""),
    }


def _pick_calibration(equipment_no: str, requested: str = "") -> tuple[dict[str, Any] | None, str]:
    """挑出本次回收要交接的那条在办校准。

    指定了校准编号就用它（必须属于本设备）；否则优先取尚未结清的记录，
    没有再取最新一条（已确认的历史校准也可随回收留档）。
    """
    rows = calibrations_for(equipment_no)
    if requested:
        for row in rows:
            if str(row.get("id")) == str(requested):
                return row, ""
        return None, f"校准记录 {requested} 不属于设备 {equipment_no}"
    if not rows:
        return None, ""
    unfinished = [row for row in rows if row.get("status") != "已确认"]
    pool = unfinished or rows
    return max(pool, key=lambda row: int(row.get("id", 0))), ""


def _next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0)) for row in rows), default=0) + 1


def _next_number(prefix: str, field: str, rows: list[dict[str, Any]]) -> str:
    existing = {str(row.get(field) or "") for row in rows}
    seq = len(rows) + 1
    while f"{prefix}-2026-{seq:04d}" in existing:
        seq += 1
    return f"{prefix}-2026-{seq:04d}"


def _sync_equipment_state(row: dict[str, Any], status: str | None = None) -> None:
    equipment = store.find("equipment_deploy", int(row.get("原部署记录") or 0))
    if equipment is None:
        return
    state = status or str(row.get("status") or "")
    if state == ARCHIVED:
        return
    equipment["status"] = "回收交接中"
    equipment["设备状态"] = "回收交接中"
    equipment["回收交接状态"] = state
    equipment["pending"] = True


def _sync_calibration_state(row: dict[str, Any]) -> None:
    """处置单上的校准交接分类跟随关联校准的当前状态。"""
    if row.get("校准编号") in ("", None):
        row["校准交接状态"] = "无在办校准"
        return
    calibration = store.find("data_calibration", int(row["校准编号"]))
    if calibration is not None:
        row["校准交接状态"] = calibration_handover_state(calibration)


def _next_step_hint(row: dict[str, Any]) -> str:
    status = row.get("status")
    if status == ARCHIVED:
        return "本轮校准事实已随单归档，无需再处理"
    if row.get("回执暂扣"):
        return f"回执 {row.get('回执编号')} 暂扣中：先在接手页面按同一编号重发，再判断归档"
    calibration = None
    if row.get("校准编号") not in ("", None):
        calibration = store.find("data_calibration", int(row["校准编号"]))
    if status == WAITING:
        return "尚未接手：收机人接手后才能处理归档"
    if row.get("校准编号") in ("", None):
        return "该设备无在办校准，接手后可直接归档"
    if calibration is None:
        return "关联校准记录不存在，须先补齐校准事实再归档"
    cal_status = str(calibration.get("status") or "")
    if cal_status == "已确认":
        return "校准已确认结果，可直接确认归档"
    if cal_status == "已校准":
        return "校准已提交但未确认结果：先完成确认，不能跳级标成确认结果"
    if cal_status == "不合格":
        return "校准结果不合格：先继续完成校准并确认，再办理归档"
    return "校准尚未提交：先继续完成校准并确认，再办理归档"


def readiness(row: dict[str, Any]) -> dict[str, Any]:
    """收机人视角的归档判断：可直接归档还是仍须确认。"""
    calibration = None
    if row.get("校准编号") not in ("", None):
        calibration = store.find("data_calibration", int(row["校准编号"]))
    cal_status = str((calibration or {}).get("status") or "")
    handover_state = (
        row.get("校准交接状态")
        or (calibration_handover_state(calibration) if calibration else "无在办校准")
    )
    no_calibration = row.get("校准编号") in ("", None)
    ready = (
        row.get("status") != ARCHIVED
        and row.get("status") != WAITING
        and not row.get("回执暂扣")
        and (cal_status == "已确认" or no_calibration)
    )
    return {
        "处置单号": row.get("处置单号"),
        "处置单状态": row.get("status"),
        "可直接归档": bool(ready),
        "仍须确认": not ready and row.get("status") != ARCHIVED,
        "校准当前状态": cal_status,
        "校准交接状态": handover_state,
        "建议": _next_step_hint(row),
        "本轮校准": calibration_note(calibration),
        "归档后保留校准事实": {
            "校准编号": row.get("校准编号"),
            "校准项目": row.get("校准项目"),
            "确认时状态": row.get("已确认校准状态") or cal_status,
            "实测值": row.get("已确认校准实测值") or (calibration or {}).get("实测值", ""),
            "偏差": row.get("已确认校准偏差") or (calibration or {}).get("偏差分析", ""),
            "校准人": row.get("已确认校准人") or (calibration or {}).get("校准人", ""),
            "校准日期": row.get("已确认校准日期") or (calibration or {}).get("校准日期", ""),
        },
    }


def available_actions(row: dict[str, Any]) -> list[str]:
    status = row.get("status")
    if status == WAITING:
        return ["接手处置单"]
    if status in (IN_PROGRESS, WAITING_CALIBRATION):
        actions = ["退回继续校准"]
        if row.get("回执暂扣"):
            actions.append("按回执编号重发")
        actions.append("确认处置归档")
        return actions
    return []


def handover_view(row: dict[str, Any]) -> dict[str, Any]:
    """处置单展示视图：附带校准事实、归档判断和可执行动作。"""
    view = dict(row)
    calibration = None
    if row.get("校准编号") not in ("", None):
        calibration = store.find("data_calibration", int(row["校准编号"]))
    view["校准事实"] = calibration_note(calibration)
    # 每行都补齐字段，表格列不会因为个别记录缺键而显示空白错位。
    for field in HANDOVER_FIELDS:
        view.setdefault(field, "")
    view.setdefault("归属部署记录", row.get("原部署记录"))
    # 数据校准据此识别在办的仪器项目：处置单 + 关联校准即「在办」。
    view["在办校准"] = [
        calibration_note(item)
        for item in calibrations_under_handover(str(row.get("设备编号") or ""))
    ]
    view["归档判断"] = readiness(row)
    view["可执行动作"] = available_actions(row)
    view["下一步建议"] = _next_step_hint(row)
    return view


def create_for_equipment(
    equipment: dict[str, Any],
    *,
    operator: str,
    receiver: str,
    calibration_id: str = "",
    remark: str = "",
) -> tuple[dict[str, Any] | None, str, bool]:
    """发起回收交接。返回 (单据, 错误, 是否续用了已有单据)。"""
    equipment_no = str(equipment.get("设备编号") or "").strip()
    existing = open_handover_for(equipment_no)
    if existing is not None:
        # 重复提交：不新开单。未实际接手前，接手人以最近一次真实提交为准；
        # 一旦接手处置单，接手人不再被后续提交改写。
        if receiver and existing.get("status") == WAITING:
            existing["接手人"] = receiver
        existing["重复提交次数"] = int(existing.get("重复提交次数", 0)) + 1
        existing["最近提交时间"] = "2026-11-29"
        return existing, "", True

    if equipment.get("status") not in RECOVERABLE_STATUSES:
        return None, (
            f"设备 {equipment_no} 当前状态为「{equipment.get('status')}」，"
            "不能发起回收交接；已回收设备重新部署须新登记设备记录"
        ), False

    calibration, error = _pick_calibration(equipment_no, calibration_id)
    if error:
        return None, error, False

    rows = handovers()
    row: dict[str, Any] = {
        "id": _next_id(rows),
        "status": WAITING,
        "pending": True,
        "abnormal": False,
        "处置单号": _next_number("RCV", "处置单号", rows),
        "设备编号": equipment_no,
        "设备类型": equipment.get("设备类型", ""),
        "部署站点": equipment.get("部署站点", ""),
        "原部署记录": equipment.get("id"),
        "校准编号": calibration.get("id") if calibration else "",
        "校准项目": calibration.get("校准项目", "") if calibration else "",
        "校准交接状态": calibration_handover_state(calibration) if calibration else "无在办校准",
        "回执编号": _next_number("RCPT", "回执编号", rows),
        "回执暂扣": False,
        "暂扣原因": "",
        "交接人": operator or str(equipment.get("负责人") or ""),
        "接手人": receiver,
        "交接时间": _text(equipment, "回收日期") or "2026-11-29",
        "待接手时间": "",
        "接手结论": "",
        "确认结论": "",
        "确认时间": "",
        "校准已移交": False,
        "确认即移交": False,
        "处理结果": "",
        "备注说明": remark,
        "重复提交次数": 0,
        "已扣回执": [],
        "已重发回执": [],
    }
    rows.append(row)
    if calibration is not None:
        calibration["回收处置单号"] = row["处置单号"]
        calibration["回收交接状态"] = row["校准交接状态"]
    equipment["status"] = "回收交接中"
    equipment["pending"] = True
    equipment["设备状态"] = "回收交接中"
    equipment["回收处置单"] = row["处置单号"]
    equipment["回收处置单号"] = row["处置单号"]
    equipment["回收处置单ID"] = row["id"]
    equipment["回收交接状态"] = WAITING
    return row, "", False


def accept(row: dict[str, Any], receiver: str) -> tuple[dict[str, Any] | None, str]:
    if row.get("status") == ARCHIVED:
        return None, f"处置单 {row.get('处置单号')} 已归档，不能接手"
    if row.get("status") == IN_PROGRESS and row.get("接手人"):
        return None, f"处置单 {row.get('处置单号')} 已由 {row.get('接手人')} 接手"
    receiver = receiver.strip() or str(row.get("接手人") or "").strip()
    if not receiver:
        return None, "接手处置单需要填写接手人"
    row["接手人"] = receiver
    if not row.get("待接手时间"):
        row["待接手时间"] = "2026-11-29"
    row["status"] = IN_PROGRESS
    row["pending"] = True
    _sync_calibration_state(row)
    _sync_equipment_state(row)
    verdict = readiness(row)
    if verdict["可直接归档"]:
        return row, f"处置单 {row.get('处置单号')} 已由 {receiver} 接手，校准已结清，可直接归档"
    return row, (
        f"处置单 {row.get('处置单号')} 已由 {receiver} 接手；"
        f"但校准仍为「{verdict['校准当前状态']}」，须先继续完成校准再归档"
    )


def request_more_calibration(row: dict[str, Any], note: str) -> tuple[dict[str, Any] | None, str]:
    if row.get("status") not in (WAITING, IN_PROGRESS, WAITING_CALIBRATION):
        return None, f"处置单 {row.get('处置单号')} 已归档，校准已结清"
    row["status"] = WAITING_CALIBRATION
    row["pending"] = True
    row["接手结论"] = note or "校准尚未结清，先继续完成校准"
    _sync_equipment_state(row)
    return row, f"处置单 {row.get('处置单号')} 已退回校准，等待校准结果结清"


def archive(row: dict[str, Any], note: str) -> tuple[dict[str, Any] | None, str]:
    """确认结清并归档，把本轮校准事实留在处置单上。"""
    if row.get("status") == ARCHIVED:
        return None, f"处置单 {row.get('处置单号')} 已归档，不能重复归档"
    if row.get("status") == WAITING:
        return None, f"处置单 {row.get('处置单号')} 尚未接手，不能归档"
    if row.get("回执暂扣"):
        return None, "存在暂扣回执，须先用同一回执编号从接手页面重发后再归档"

    calibration_id = row.get("校准编号")
    calibration = None
    if calibration_id not in ("", None):
        calibration = store.find("data_calibration", int(calibration_id))
        if calibration is None:
            return None, "处置单关联的校准记录已不存在，无法核对校准事实"
    if calibration is not None and calibration.get("status") != "已确认":
        return None, (
            f"校准当前为「{calibration.get('status')}」，"
            "未确认结果不能直接归档；请继续完成校准并确认后再归档"
        )

    # 归档留痕：本轮校准事实固化在处置单上，校准记录本身不改写。
    if calibration is not None:
        row["校准交接状态"] = calibration_handover_state(calibration)
        row["已确认校准状态"] = calibration.get("status")
        row["已确认校准实测值"] = calibration.get("实测值")
        row["已确认校准偏差"] = calibration.get("偏差分析")
        row["已确认校准人"] = calibration.get("校准人")
        row["已确认校准日期"] = calibration.get("校准日期")
    else:
        row["校准交接状态"] = "无在办校准"
        row["已确认校准状态"] = "无在办校准"
    row["校准已移交"] = True
    row["确认即移交"] = True
    row["确认结论"] = note or "校准已结清，同意归档"
    row["确认时间"] = "2026-11-29"
    row["处理结果"] = "已归档"
    row["status"] = ARCHIVED
    row["pending"] = False
    row["abnormal"] = False
    message = f"处置单 {row.get('处置单号')} 已归档，本轮校准事实已随单保留"

    if calibration is not None:
        calibration["已移交"] = True
        calibration["移交时间"] = "2026-11-29"
        calibration["回收交接状态"] = "已移交归档"

    equipment = store.find("equipment_deploy", int(row.get("原部署记录") or 0))
    if equipment is not None:
        equipment["status"] = "已回收"
        equipment["设备状态"] = "已回收"
        equipment["pending"] = False
        equipment["回收交接状态"] = ARCHIVED
        equipment["回收处置单"] = row.get("处置单号")
    return row, message


def withhold_receipt(
    row: dict[str, Any],
    origin: str,
    receipt: str = "",
) -> tuple[dict[str, Any] | None, str]:
    """交接与校准结果同时到达时，把回执暂扣一次，等接手人按原编号重发。"""
    if row.get("status") == ARCHIVED:
        return None, f"处置单 {row.get('处置单号')} 已归档，回执不能再暂扣"
    receipt = receipt or str(row.get("回执编号") or "")
    if not receipt:
        return None, "缺少回执编号，无法暂扣"
    held = list(row.get("已扣回执") or [])
    if receipt in held:
        return row, "该回执已暂扣过，等待接手人重发"
    held.append(receipt)
    row["已扣回执"] = held
    row["回执暂扣"] = True
    row["暂扣原因"] = origin or "回收交接与校准结果同时提交"
    row["pending"] = True
    return row, ""


def resend_receipt(row: dict[str, Any], receipt: str) -> tuple[dict[str, Any] | None, str, bool]:
    """按同一回执编号重发。返回 (单据, 错误, 是否重复重发)。"""
    expected = str(row.get("回执编号") or "")
    receipt = receipt.strip()
    if not receipt:
        return None, "重发需要原回执编号", False
    if receipt != expected:
        return None, f"回执编号不匹配：处置单要求 {expected}，收到 {receipt}", False
    resent = list(row.get("已重发回执") or [])
    duplicate = receipt in resent
    if not row.get("回执暂扣"):
        if duplicate:
            return row, "该回执此前已重发过，未重复入账", True
        return None, f"回执 {receipt} 当前未暂扣，无需重发", False
    if receipt not in resent:
        resent.append(receipt)
    row["已重发回执"] = resent
    row["回执暂扣"] = False
    row["回执重发时间"] = "2026-11-29"
    row["pending"] = row.get("status") != ARCHIVED
    if row.get("status") == WAITING:
        row["status"] = IN_PROGRESS
    if duplicate:
        return row, "该回执此前已重发过，未重复入账", True
    return row, f"回执 {receipt} 已按原编号重发", False


def on_calibration_submitted(calibration: dict[str, Any], origin: str) -> dict[str, Any] | None:
    """校准提交时若该设备正有未归档的处置单，暂扣一次回执。"""
    equipment_no = str(calibration.get("仪器编号") or "").strip()
    handover = open_handover_for(equipment_no)
    if handover is None:
        return None
    if handover.get("校准编号") not in ("", None) and int(handover["校准编号"]) != int(calibration.get("id", 0)):
        return None
    hold, _ = withhold_receipt(handover, origin)
    return hold


def equipment_handover_info(deploy_record_id: int, equipment_no: str) -> dict[str, Any]:
    """部署页读取：当前回收处置单、归档判断与历史归档留档。"""
    current = open_handover_for(equipment_no)
    if current is None:
        archived = [
            row for row in reversed(handovers_for_equipment(equipment_no))
            if row.get("原部署记录") == deploy_record_id and row.get("status") == ARCHIVED
        ]
        current = archived[0] if archived else None
        if current is None:
            # 设备可能换过部署记录，兜底取该编号最近一次归档单。
            archived_all = [
                row for row in reversed(handovers_for_equipment(equipment_no))
                if row.get("status") == ARCHIVED
            ]
            current = archived_all[0] if archived_all else None
    if current is None:
        return {
            "回收处置单号": "",
            "回收处置单ID": None,
            "可以办理归档": False,
            "归档判断": None,
        }
    return {
        "回收处置单号": current.get("处置单号"),
        "回收处置单ID": current.get("id"),
        "回收处置单状态": current.get("status"),
        "可以办理归档": readiness(current).get("可直接归档", False),
        "归档判断": readiness(current),
    }


class RecoveryHandoverService(BaseModuleService):
    """回收处置单服务：单据存放在辅助表，不在业务模块清册里。"""

    MODULE = HANDOVER
    ENTITY = "回收处置单"
    LIST_FIELDS = HANDOVER_FIELDS
    STATUS_ORDER = [WAITING, IN_PROGRESS, WAITING_CALIBRATION, ARCHIVED]
    ACTION_RULES = {
        "接手处置单": IN_PROGRESS,
        "退回继续校准": WAITING_CALIBRATION,
        "确认处置归档": ARCHIVED,
    }

    def list_entries(
        self,
        *,
        filters: dict[str, str] | None = None,
        keyword: str | None = None,
        status: str | None = None,
        page: int = 1,
        size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        rows = [handover_view(row) for row in handovers()]
        for row in rows:
            if not row.get("归属部署记录"):
                row["归属部署记录"] = row.get("原部署记录")
        for field, expected in (filters or {}).items():
            if field in self.LIST_FIELDS:
                rows = [
                    row for row in rows
                    if expected.casefold() in str(row.get(field, "")).casefold()
                ]
        if keyword:
            field = self.LIST_FIELDS[0]
            rows = [row for row in rows if keyword.casefold() in str(row.get(field, "")).casefold()]
        if status:
            rows = [row for row in rows if row.get("status") == status]
        total = len(rows)
        start = (page - 1) * size
        return rows[start:start + size], total

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        row = find_handover(entry_id)
        return handover_view(row) if row is not None else None

    def create_entry_result(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        return None, (
            "回收处置单由设备部署页的「回收设备」动作生成，"
            "请先选择设备与在办校准后再交接"
        )

    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        values = values or {}
        row = find_handover(entry_id)
        if row is None:
            return None, f"回收处置单 {entry_id} 不存在"
        if action == "接手处置单":
            return accept(row, _text(values, "接手人"))
        if action == "退回继续校准":
            return request_more_calibration(row, _text(values, "说明"))
        if action == "确认处置归档":
            return archive(row, _text(values, "结论"))
        if action == "暂扣回执":
            return withhold_receipt(
                row, _text(values, "来源") or "人工暂扣", _text(values, "回执编号"))
        if action == "按回执编号重发":
            resend, message, _duplicate = resend_receipt(row, _text(values, "回执编号"))
            return resend, message
        return None, f"动作「{action}」不属于回收处置单可执行范围"

    def domain_snapshot(self) -> dict[str, Any]:
        rows = handovers()
        return {
            "module": HANDOVER,
            "entity": self.ENTITY,
            "artifact": "回收处置单",
            "count": len(rows),
            "by_status": {
                status: sum(1 for row in rows if row.get("status") == status)
                for status in self.STATUS_ORDER
            },
            "abnormal": sum(1 for row in rows if row.get("回执暂扣")),
        }
