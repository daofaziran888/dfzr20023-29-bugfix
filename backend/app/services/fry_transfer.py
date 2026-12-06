"""鱼苗转区领域服务：水面交接、离线回执上传与转区核验待办。

转区在水面完成，离线终端稍后上传「交接前在哪个区完成点收」与「实际完成时刻」。
核验通过后苗批才改籍：海域编号更新为转入区，原海域编号留痕，海域投苗依据号不变，
保证历史收获回执回查时仍能定位原 Q 号与旧规格。
"""
from __future__ import annotations

import re
from typing import Any

from app.services.base import BaseModuleService
from app.services import sourcing
from app.store import store


class FryTransferService(BaseModuleService):
    MODULE = "fry_transfer"
    ENTITY = "鱼苗转区"
    OPERATION_TERM = "提交核验"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "转区依据号", "海域投苗依据号", "鱼苗品种", "原海域编号", "转入海域编号",
        "申请日期", "点收海域编号", "实际完成时刻", "交接尾数", "申请人",
        "核验人", "预测结论", "备注",
    ]
    REQUIRED_FIELDS = ["海域投苗依据号", "原海域编号", "转入海域编号", "申请日期", "交接尾数"]
    STATUS_ORDER = ["草稿", "待核验", "已核验", "已撤回"]
    ACTION_RULES = {"提交核验": "待核验", "核验通过": "已核验", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _next_transfer_no(self, rows: list[dict[str, Any]], apply_date: str) -> str:
        date_part = re.sub(r"\D", "", apply_date)[:8] or "00000000"
        prefix = f"TRF-{date_part}-"
        seq = max(
            (int(m.group(1)) for row in rows
             if (m := re.fullmatch(re.escape(prefix) + r"(\d{3})",
                                   str(row.get("转区依据号", ""))))),
            default=0,
        )
        return f"{prefix}{seq + 1:03d}"

    def _sync_prediction(self, entry: dict[str, Any]) -> None:
        """把两个海域当前的出塘预测结论同步到转区核验待办。"""
        parts = []
        for label, zone_no in (("原海域", entry.get("原海域编号")),
                               ("转入海域", entry.get("转入海域编号"))):
            verdict = sourcing.resolve_source(str(zone_no or ""))
            spec = verdict.get("estimated_spec")
            if verdict.get("usable"):
                parts.append(
                    f"{label}{zone_no}：依据号{verdict['basis_no']}，"
                    f"存活{verdict['survival_rate']}，预测{spec}"
                )
            elif spec:
                # 转区待核期间预测仍可展示，但确认被暂停
                parts.append(
                    f"{label}{zone_no}：依据号{verdict.get('basis_no')}，"
                    f"预测{spec}（确认暂停：{verdict['message']}）"
                )
            else:
                parts.append(f"{label}{zone_no}：{verdict['message']}")
        entry["预测结论"] = "；".join(parts)

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        errors = []
        basis_no = str(values.get("海域投苗依据号", "")).strip()
        fry = sourcing.find_fry_by_basis(basis_no)
        if fry is None:
            errors.append(f"海域投苗依据号 {basis_no or '（空）'} 查不到鱼苗批次")
        origin = str(values.get("原海域编号", "")).strip()
        target = str(values.get("转入海域编号", "")).strip()
        origin_zone = sourcing.find_zone(origin) if origin else None
        target_zone = sourcing.find_zone(target) if target else None
        if origin and origin_zone is None:
            errors.append(f"原海域 {origin} 未在养殖区登记中找到")
        if target and target_zone is None:
            errors.append(f"转入海域 {target} 未在养殖区登记中找到")
        if origin == target and origin:
            errors.append("原海域与转入海域不能相同")
        if fry is not None and origin and str(fry.get("海域编号", "")) != origin:
            errors.append(
                f"苗批 {basis_no} 当前归属 {fry.get('海域编号') or '未分配海域'}，"
                f"与原海域 {origin} 不一致"
            )
        if fry is not None and target_zone is not None and \
                str(fry.get("鱼苗品种", "")) != str(target_zone.get("养殖品种", "")):
            errors.append(
                f"转入海域 {target} 养殖品种 {target_zone.get('养殖品种')} "
                f"与苗批品种 {fry.get('鱼苗品种')} 不符"
            )
        try:
            qty = int(values.get("交接尾数", 0))
            if qty <= 0:
                errors.append("交接尾数必须大于0")
        except (ValueError, TypeError):
            errors.append("交接尾数需为有效整数")
        rows = store.rows(self.MODULE)
        if basis_no and sourcing.open_transfers_for_basis(basis_no):
            errors.append(f"苗批 {basis_no} 已有未办结的转区核验待办，不能重复发起")
        if errors:
            return None, errors
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        apply_date = str(values.get("申请日期", ""))
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        entry["转区依据号"] = str(values.get("转区依据号", "")).strip() \
            or self._next_transfer_no(rows, apply_date)
        entry["海域投苗依据号"] = basis_no
        entry["原海域编号"] = origin
        entry["转入海域编号"] = target
        entry["鱼苗品种"] = fry.get("鱼苗品种", "") if fry else values.get("鱼苗品种", "")
        entry["点收海域编号"] = str(values.get("点收海域编号", "")).strip()
        entry["实际完成时刻"] = str(values.get("实际完成时刻", "")).strip()
        entry["核验人"] = str(values.get("核验人", "")).strip()
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = False
        self._sync_prediction(entry)
        rows.append(entry)
        return entry, []

    def upload_receipt(
        self, entry_id: int, point_zone: str, finished_at: str
    ) -> tuple[dict[str, Any] | None, str]:
        """离线终端上传交接点收回执：点收海域 + 实际完成时刻。"""
        point_zone = str(point_zone or "").strip()
        finished_at = str(finished_at or "").strip()
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            if entry.get("status") not in ("草稿", "待核验"):
                return None, f"转区依据 {entry.get('转区依据号')} 已办结，不能补传回执"
            if not point_zone or not finished_at:
                return None, "回执必须包含点收海域编号与实际完成时刻"
            if point_zone not in (entry.get("原海域编号"), entry.get("转入海域编号")):
                return None, (
                    f"点收海域 {point_zone} 必须是原海域 {entry.get('原海域编号')} "
                    f"或转入海域 {entry.get('转入海域编号')} 之一"
                )
            entry["点收海域编号"] = point_zone
            entry["实际完成时刻"] = finished_at
            self._sync_prediction(entry)
            return entry, f"转区回执已上传（{point_zone} / {finished_at}）"

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            entry, message = self._run_action(entry_id, action)
        if entry is not None and action == "核验通过":
            # 核验通过后苗批改籍，单独事务写 fry_batch，避免跨模块同事务冲突
            ok, rezone_msg = self._apply_rezone(entry)
            if not ok:
                return None, rezone_msg
        return entry, message

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        if action == "核验通过":
            if not entry.get("点收海域编号") or not entry.get("实际完成时刻"):
                return None, (
                    "缺少离线点收回执（点收海域编号、实际完成时刻），"
                    "请先上传交接终端回执再核验"
                )
            fry = sourcing.find_fry_by_basis(str(entry.get("海域投苗依据号", "")))
            if fry is None:
                return None, f"苗批 {entry.get('海域投苗依据号')} 不存在，无法改籍"
            if str(fry.get("海域编号", "")) != str(entry.get("原海域编号", "")):
                return None, (
                    f"苗批 {entry.get('海域投苗依据号')} 已不在原海域 "
                    f"{entry.get('原海域编号')}，转区依据失效"
                )
        entry["status"] = target
        entry["pending"] = target not in ("已核验", self.STATUS_ORDER[-1])
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        self._sync_prediction(entry)
        return entry, f"{self.ENTITY}已{action}"

    def _apply_rezone(self, entry: dict[str, Any]) -> tuple[bool, str]:
        """核验通过：苗批转至转入海域，原海域编号留痕，依据号保持不变。"""
        basis_no = str(entry.get("海域投苗依据号", ""))
        target = str(entry.get("转入海域编号", ""))
        with store.edit("fry_batch"):
            fry = sourcing.find_fry_by_basis(basis_no)
            if fry is None:
                return False, f"苗批 {basis_no} 不存在，转区改籍失败"
            fry["原海域编号"] = str(fry.get("海域编号", ""))
            fry["海域编号"] = target
        return True, ""

    def pending_todos(self) -> list[dict[str, Any]]:
        """转区核验待办，每次查询时刷新两侧海域的预测结论。"""
        todos = []
        for row in store.rows(self.MODULE):
            if row.get("status") not in sourcing.TRANSFER_OPEN_STATUSES:
                continue
            self._sync_prediction(row)
            todos.append(row)
        return todos
