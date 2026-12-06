"""跨区串苗修复、转区核验与收获来源守卫的端到端测试。"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient


class FryTransferHarvestTests(unittest.TestCase):
    """覆盖 AQUA-091/092 同品种串苗、离线回执、并发占用与历史回执兼容。"""

    @classmethod
    def setUpClass(cls):
        cls.tempdir = tempfile.TemporaryDirectory()
        db_path = str(Path(cls.tempdir.name) / "transfer.sqlite3")
        with patch.dict(os.environ, {"WORKBENCH_DB": db_path}):
            from app.main import app  # noqa: F401
            from app.store import store
            # store 是进程级单例，路径在首次导入时确定；与其他测试类共用进程时
            # 显式重指到本类独立数据库并重新建表，避免读到已被清理的临时目录
            store.path = Path(db_path)
            store.path.parent.mkdir(parents=True, exist_ok=True)
            import sqlite3
            with sqlite3.connect(db_path) as db:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS modules "
                    "(name TEXT PRIMARY KEY, records TEXT NOT NULL)"
                )
            cls.client = TestClient(app)
            # 新库需要补入示例数据（Store 初始化只在首次构造时播种）
            from app.seed import SEED_ROWS
            import json as _json
            with sqlite3.connect(db_path) as db:
                db.executemany(
                    "INSERT OR IGNORE INTO modules VALUES (?,?)",
                    [(name, _json.dumps(rows, ensure_ascii=False))
                     for name, rows in SEED_ROWS.items()],
                )

    @classmethod
    def tearDownClass(cls):
        cls.tempdir.cleanup()

    # ---------- 来源判定：跨区串苗与草稿隔离 ----------

    def test_01_predict_091_uses_local_q91(self):
        resp = self.client.get("/api/cross/harvest/predict/AQUA-091")
        data = resp.json()
        self.assertTrue(data["ok"])
        pred = data["prediction"]
        # 转区待核期间预测结论照常给出，但确认被暂停
        self.assertEqual(pred["basis_no"], "Q91")
        self.assertEqual(pred["survival_rate"], "80%")
        # 10尾/m³ × 80% × 40 = 320g/尾
        self.assertEqual(pred["estimated_spec"], "约320g/尾")
        self.assertTrue(pred["blocked"])
        self.assertFalse(pred["usable"])

    def test_02_predict_092_missing_source_not_draft_360g(self):
        resp = self.client.get("/api/cross/harvest/predict/AQUA-092")
        data = resp.json()
        self.assertTrue(data["ok"])
        pred = data["prediction"]
        self.assertFalse(pred["usable"])
        self.assertEqual(pred["reason"], "source_missing")
        self.assertIsNone(pred["estimated_spec"])
        # 绝不能把草稿 Q92 的 90% 存活算成 360g
        self.assertNotIn("360", str(pred))
        self.assertIn("缺少有效投苗来源", data["message"])

    def test_03_source_endpoint_explains_cross_zone(self):
        resp = self.client.get("/api/cross/harvest/source/AQUA-092")
        verdict = resp.json()["verdict"]
        self.assertFalse(verdict["usable"])
        self.assertIn("Q91", verdict["message"])
        self.assertIn("AQUA-091", verdict["message"])
        self.assertIn("不能跨区串用", verdict["message"])

    def test_04_draft_fry_never_effective_source(self):
        from app.services import sourcing
        effective = {row["海域投苗依据号"] for row in sourcing.effective_fry_batches()}
        self.assertIn("Q91", effective)
        self.assertNotIn("Q92", effective)  # 草稿不得成为有效来源

    # ---------- 转区待办与预测结论同步 ----------

    def test_05_transfer_todo_synced_with_predictions(self):
        resp = self.client.get("/api/cross/fry/transfer/todos")
        data = resp.json()
        self.assertTrue(data["ok"])
        self.assertGreaterEqual(data["total"], 1)
        todo = next(t for t in data["todos"] if t["海域投苗依据号"] == "Q91")
        self.assertEqual(todo["status"], "待核验")
        self.assertIn("AQUA-091", todo["预测结论"])
        self.assertIn("约320g/尾", todo["预测结论"])

    def test_06_old_zone_confirm_blocked_while_transfer_open(self):
        # 在 091 登记新收获并尝试确认，转区待核期间必须被拦截
        create = self.client.post("/api/harvest", json={
            "values": {
                "收获日期": "2026-12-06", "养殖区": "AQUA-091", "出塘规格": "约320g/尾",
                "总重量": "1000kg", "操作员": "旧区收获员",
            }
        })
        self.assertTrue(create.json()["ok"])
        harvest_id = create.json()["entry"]["id"]
        resp = self.client.post(
            f"/api/harvest/{harvest_id}/actions", json={"action": "提交收获批次"})
        data = resp.json()
        self.assertFalse(data["ok"])
        self.assertIn("Q91", data["message"])
        self.assertIn("转区", data["message"])

    # ---------- 离线回执上传 ----------

    def test_07_receipt_requires_point_zone_and_time(self):
        resp = self.client.post("/api/cross/fry/transfer/1/receipt", json={
            "point_zone": "", "finished_at": ""})
        self.assertFalse(resp.json()["ok"])

    def test_08_receipt_point_zone_must_be_participant(self):
        resp = self.client.post("/api/cross/fry/transfer/1/receipt", json={
            "point_zone": "AQUA-001", "finished_at": "2026-12-06 09:30"})
        self.assertFalse(resp.json()["ok"])
        self.assertIn("点收海域", resp.json()["message"])

    def test_09_upload_offline_receipt_then_inflight_confirm_names_checker(self):
        resp = self.client.post("/api/cross/fry/transfer/1/receipt", json={
            "point_zone": "AQUA-092",
            "finished_at": "2026-12-06 08:45",
        })
        self.assertTrue(resp.json()["ok"], resp.json())
        entry = resp.json()["entry"]
        self.assertEqual(entry["点收海域编号"], "AQUA-092")
        self.assertEqual(entry["实际完成时刻"], "2026-12-06 08:45")
        # 旧区收获员在途确认：页面需说明由谁继续核查、原海域与完成时刻可查
        verdict = self.client.get(
            "/api/cross/harvest/source/AQUA-091").json()["verdict"]
        self.assertFalse(verdict["usable"])
        self.assertEqual(verdict["reason"], "transfer_receipt_pending_verify")
        self.assertIn("AQUA-092", verdict["message"])
        self.assertIn("2026-12-06 08:45", verdict["message"])
        self.assertEqual(verdict["transfer"]["点收海域编号"], "AQUA-092")

    def test_10_verify_without_receipt_rejected(self):
        # 新建同品种海域与转区单，缺回执时核验必须失败
        farm = self.client.post("/api/aquafarm", json={
            "values": {
                "海域编号": "AQUA-093", "养殖品种": "大黄鱼", "投放密度": "10尾/m³",
                "面积": "1.0公顷", "负责人": "测试员", "建区日期": "2026-12-01",
            }
        })
        self.assertTrue(farm.json()["ok"])
        create = self.client.post("/api/fry_transfer", json={
            "values": {
                "海域投苗依据号": "Q01", "原海域编号": "AQUA-001",
                "转入海域编号": "AQUA-093", "申请日期": "2026-12-06",
                "交接尾数": 1000, "申请人": "测试员",
            }
        })
        self.assertTrue(create.json()["ok"], create.json())
        transfer_id = create.json()["entry"]["id"]
        resp = self.client.post(
            f"/api/fry_transfer/{transfer_id}/actions", json={"action": "核验通过"})
        self.assertFalse(resp.json()["ok"])
        self.assertIn("回执", resp.json()["message"])

    def test_11_full_rezone_flow_and_frozen_history(self):
        # 核验通过后苗批改籍：Q91 归 092，原海域留痕，依据号不变
        resp = self.client.post("/api/fry_transfer/1/actions", json={"action": "核验通过"})
        self.assertTrue(resp.json()["ok"], resp.json())
        from app.services import sourcing
        fry = sourcing.find_fry_by_basis("Q91")
        self.assertEqual(fry["海域编号"], "AQUA-092")
        self.assertEqual(fry["原海域编号"], "AQUA-091")
        # 改籍后 091 缺少来源，092 拿到 Q91
        self.assertFalse(
            sourcing.resolve_source("AQUA-091")["usable"])
        verdict_092 = sourcing.resolve_source("AQUA-092")
        self.assertTrue(verdict_092["usable"])
        self.assertEqual(verdict_092["basis_no"], "Q91")
        # 历史已办结收获回执保留原 Q91、原海域与旧规格
        history = next(
            r for r in sourcing.store.rows("harvest")
            if r.get("海域投苗依据号") == "Q91" and r["status"] == "已确认"
        )
        snapshot = history["_source_snapshot"]
        self.assertEqual(snapshot["basis_no"], "Q91")
        self.assertEqual(snapshot["zone"], "AQUA-091")
        self.assertEqual(snapshot["estimated_spec"], "约320g/尾")

    # ---------- 并发确认不能各占同一份苗 ----------

    def test_12_concurrent_confirm_cannot_share_basis(self):
        # 改籍后在 092 用 Q91 登记两份收获，第一份确认后第二份必须被拒
        first = self.client.post("/api/harvest", json={
            "values": {
                "收获日期": "2026-12-06", "养殖区": "AQUA-092", "出塘规格": "约320g/尾",
                "总重量": "800kg", "操作员": "转区核验查询人",
            }
        })
        first_id = first.json()["entry"]["id"]
        second = self.client.post("/api/harvest", json={
            "values": {
                "收获日期": "2026-12-06", "养殖区": "AQUA-092", "出塘规格": "约320g/尾",
                "总重量": "800kg", "操作员": "转区核验查询人",
            }
        })
        second_id = second.json()["entry"]["id"]
        ok = self.client.post(
            f"/api/harvest/{first_id}/actions", json={"action": "提交收获批次"})
        # Q91 已被历史收获 id=6 占用，第一份也应被拒，验证占用守卫生效
        self.assertFalse(ok.json()["ok"])
        self.assertIn("占用", ok.json()["message"])
        # 撤回历史占用后，第一份可确认，第二份仍因第一份占用被拒
        history = next(
            r for r in sourcing_store_rows()
            if r.get("海域投苗依据号") == "Q91" and r["status"] == "已确认"
        )
        self.client.post(
            f"/api/harvest/{history['id']}/actions", json={"action": "撤回记录"})
        ok2 = self.client.post(
            f"/api/harvest/{first_id}/actions", json={"action": "提交收获批次"})
        self.assertTrue(ok2.json()["ok"], ok2.json())
        clash = self.client.post(
            f"/api/harvest/{second_id}/actions", json={"action": "提交收获批次"})
        self.assertFalse(clash.json()["ok"])
        self.assertIn("不能重复确认同一份苗", clash.json()["message"])

    def test_13_wrong_basis_number_rejected(self):
        # 手工指定别的依据号不能通过确认
        create = self.client.post("/api/harvest", json={
            "values": {
                "收获日期": "2026-12-06", "养殖区": "AQUA-092",
                "海域投苗依据号": "Q01", "出塘规格": "约320g/尾",
                "总重量": "500kg", "操作员": "测试员",
            }
        })
        harvest_id = create.json()["entry"]["id"]
        resp = self.client.post(
            f"/api/harvest/{harvest_id}/actions", json={"action": "提交确认"})
        self.assertFalse(resp.json()["ok"])
        self.assertIn("不是", resp.json()["message"])


def sourcing_store_rows():
    from app.store import store
    return store.rows("harvest")


if __name__ == "__main__":
    unittest.main()
