"""回收交接全流程测试：覆盖题面里的验收点。

用独立进程里的 TestClient 跑，避免与其他测试共享内存数据。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def reset_store():
    """内存仓库跨用例共享，每个用例回到种子状态再跑。"""
    from app.seed import SEED_AUX_ROWS, SEED_ROWS
    from app.store import store

    store._tables = {name: [dict(row) for row in rows] for name, rows in SEED_ROWS.items()}
    store._aux_tables = {
        name: [dict(row) for row in rows] for name, rows in SEED_AUX_ROWS.items()
    }
    yield


def act(module: str, entry_id: int, action: str, values: dict | None = None) -> dict:
    resp = client.post(
        f"/api/{module}/{entry_id}/actions",
        json={"action": action, "values": values or {}},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def handover_for(equipment_no: str) -> dict:
    resp = client.get(f"/api/recovery_handover?equipment={equipment_no}")
    assert resp.status_code == 200, resp.text
    items = resp.json()["items"]
    assert items, f"{equipment_no} 应有回收处置单"
    return items[0]


class TestRecoveryHandover:
    def test_duplicate_recovery_creates_single_handover_and_keeps_receiver(self):
        first = act("equipment_deploy", 5, "回收设备", {"接手人": "孙收机"})
        assert first["ok"], first["message"]
        second = act("equipment_deploy", 5, "回收设备", {"接手人": "周收机"})
        assert second["ok"]
        assert "沿用原单" in second["message"]

        resp = client.get("/api/recovery_handover?equipment=EQUI-005")
        rows = resp.json()["items"]
        assert len([r for r in rows if r["status"] != "已归档"]) == 1
        assert rows[0]["接手人"] == "周收机", "未接手前以最近一次真实提交的接手人为准"

        # 处置单已接手后，重复提交不再改写接手人
        act("recovery_handover", rows[0]["id"], "接手处置单", {"接手人": "钱收机"})
        act("equipment_deploy", 5, "回收设备", {"接手人": "冒名者"})
        assert handover_for("EQUI-005")["接手人"] == "钱收机"

    def test_device_cannot_run_while_recovery_open(self):
        act("equipment_deploy", 5, "回收设备", {"接手人": "孙收机"})
        device = client.get("/api/equipment_deploy/5").json()
        assert device["status"] == "回收交接中"
        blocked = act("equipment_deploy", 5, "标记运行")
        assert not blocked["ok"]
        assert "不能同时开放运行" in blocked["message"] or "回收交接中" in blocked["message"]

    def test_cannot_archive_before_accept_or_before_calibration_confirmed(self):
        act("equipment_deploy", 5, "回收设备", {"接手人": "孙收机"})
        handover = handover_for("EQUI-005")
        early = act("recovery_handover", handover["id"], "确认处置归档")
        assert not early["ok"]
        assert "尚未接手" in early["message"]

        # EQUI-005 没有校准记录，接手后可归档；EQUI-001 的校准已确认，才允许直接归档。
        accepted = act("recovery_handover", handover["id"], "接手处置单", {"接手人": "孙收机"})
        assert accepted["ok"], accepted["message"]
        view = client.get(f"/api/recovery_handover/{handover['id']}").json()
        assert view["归档判断"]["可直接归档"] is True
        assert act("recovery_handover", handover["id"], "确认处置归档")["ok"]

        # 校准尚未确认时（EQUI-002 / 校准「不合格」），接手后仍不能直接归档。
        act("equipment_deploy", 2, "回收设备", {"接手人": "孙收机"})
        second = handover_for("EQUI-002")
        act("recovery_handover", second["id"], "接手处置单", {"接手人": "孙收机"})
        blocked = act("recovery_handover", second["id"], "确认处置归档")
        assert not blocked["ok"]
        assert "不合格" in blocked["message"]

    def test_jump_confirm_is_rejected(self):
        # PH-003 校准为「已校准」，EQUI-004 校准为「待校准」
        jumped = act("data_calibration", 4, "确认结果")
        assert not jumped["ok"]
        assert "不能直接标成已确认" in jumped["message"]
        # 不合格的校准也不能跳级
        act("equipment_deploy", 2, "回收设备", {"接手人": "孙收机"})
        act("recovery_handover", handover_for("EQUI-002")["id"], "接手处置单", {"接手人": "孙收机"})
        bad = act("data_calibration", 3, "确认结果")
        assert not bad["ok"]
        assert "不合格" in bad["message"]

    def test_archived_recovery_keeps_calibration_facts_and_blocks_runtime(self):
        act("equipment_deploy", 2, "回收设备", {"接手人": "孙收机"})
        handover = handover_for("EQUI-002")
        act("recovery_handover", handover["id"], "接手处置单", {"接手人": "孙收机"})
        act("data_calibration", 3, "执行校准", {"实测值": "1.03", "偏差分析": "+3.00%"})
        resend_needed = client.get(f"/api/recovery_handover/{handover['id']}").json()
        assert resend_needed["回执暂扣"] is True
        act("recovery_handover", handover["id"], "按回执编号重发",
            {"回执编号": resend_needed["回执编号"]})
        act("data_calibration", 3, "确认结果")

        archived = act("recovery_handover", handover["id"], "确认处置归档")
        assert archived["ok"], archived["message"]
        view = client.get(f"/api/recovery_handover/{handover['id']}").json()
        assert view["status"] == "已归档"
        assert view["已确认校准状态"] == "已确认"
        assert view["校准项目"] == "流速传感器"
        assert view["校准已移交"] is True

        device = client.get("/api/equipment_deploy/2").json()
        assert device["status"] == "已回收"
        blocked = act("equipment_deploy", 2, "标记运行")
        assert not blocked["ok"]
        # 重新部署必须新登记记录
        again = act("equipment_deploy", 2, "回收设备")
        assert not again["ok"]
        new_record = client.post(
            "/api/equipment_deploy",
            json={"values": {"设备编号": "EQUI-002", "设备类型": "声学多普勒流速仪", "部署站点": "东海监测站"}},
        ).json()
        assert new_record["ok"], new_record["message"]
        assert new_record["entry"]["status"] == "待部署"


class TestCrossModuleVisibility:
    """数据校准用处置单识别在办仪器项目；部署页据此办理当前归档。"""

    def test_calibration_recognises_handover_and_records_transfer(self):
        act("equipment_deploy", 6, "回收设备", {"接手人": "周收机"})
        handover = handover_for("M31")
        calibration = client.get("/api/data_calibration/6").json()
        assert calibration["回收处置单号"] == handover["处置单号"]
        assert calibration["在办识别"] == "回收处置单在办"
        assert calibration["归档判断"]["可直接归档"] is False

        act("recovery_handover", handover["id"], "接手处置单", {"接手人": "周收机"})
        act("data_calibration", 6, "执行校准", {"实测值": "8.2", "偏差分析": "+2.50%"})
        held = client.get(f"/api/recovery_handover/{handover['id']}").json()
        act("recovery_handover", handover["id"], "按回执编号重发",
            {"回执编号": held["回执编号"]})
        act("data_calibration", 6, "确认结果")
        calibration = client.get("/api/data_calibration/6").json()
        assert calibration["是否已移交"] is True
        assert calibration["回收交接状态"] == "已确认结果"
        assert calibration["回收处置单状态"] == "处理中"

        # 部署页读到「可以办理归档」后才确认归档，归档后校准事实仍可追溯。
        device = client.get("/api/equipment_deploy/6").json()
        assert device["归档判断"]["可直接归档"] is True
        act("recovery_handover", handover["id"], "确认处置归档")
        archived = client.get(f"/api/recovery_handover/{handover['id']}").json()
        assert archived["归档判断"]["归档后保留校准事实"]["校准编号"] == 6

    def test_handover_list_is_not_a_business_module(self):
        health = client.get("/api/health").json()
        assert health["modules"] == 18
        overview = client.get("/api/overview").json()
        assert len(overview["modules"]) == 18
        resp = client.get("/api/recovery_handover")
        assert resp.status_code == 200
        assert resp.json()["total"] >= 1


class TestM31ConcurrentReceipt:
    """M31：已运行设备，在校准与回收同时提交时暂扣一次回执，再从接手页面按同编号重发。"""

    def test_m31_withheld_receipt_then_resend(self):
        act("equipment_deploy", 6, "回收设备", {"接手人": "周收机"})
        handover = handover_for("M31")
        act("recovery_handover", handover["id"], "接手处置单", {"接手人": "周收机"})

        submitted = act(
            "data_calibration", 6, "执行校准",
            {"实测值": "8.1", "偏差分析": "+1.25%", "校准人": "李校准", "校准日期": "2026-11-29"},
        )
        assert submitted["ok"]
        view = client.get(f"/api/recovery_handover/{handover['id']}").json()
        assert view["回执暂扣"] is True
        assert "暂扣" in submitted["message"]

        blocked = act("recovery_handover", handover["id"], "确认处置归档")
        assert not blocked["ok"]
        assert "暂扣回执" in blocked["message"]

        wrong = act("recovery_handover", handover["id"], "按回执编号重发", {"回执编号": "RCPT-0000"})
        assert not wrong["ok"]
        resent = act(
            "recovery_handover", handover["id"], "按回执编号重发",
            {"回执编号": view["回执编号"]},
        )
        assert resent["ok"], resent["message"]
        view = client.get(f"/api/recovery_handover/{handover['id']}").json()
        assert view["回执暂扣"] is False

        # 重发后核对：校准未确认，仍须确认
        assert view["归档判断"]["可直接归档"] is False
        assert view["归档判断"]["仍须确认"] is True
        still_blocked = act("recovery_handover", handover["id"], "确认处置归档")
        assert not still_blocked["ok"]

        act("data_calibration", 6, "确认结果")
        view = client.get(f"/api/recovery_handover/{handover['id']}").json()
        assert view["归档判断"]["可直接归档"] is True
        done = act("recovery_handover", handover["id"], "确认处置归档")
        assert done["ok"], done["message"]
        view = client.get(f"/api/recovery_handover/{handover['id']}").json()
        assert view["已确认校准状态"] == "已确认"
        assert view["已确认校准实测值"] == "8.1"
