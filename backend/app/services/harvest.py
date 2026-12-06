"""收获批次领域服务：从鱼苗投放预估出塘规格，跨模块计算。

来源判定统一走 sourcing.resolve_source，预测查询与收获确认共用同一份逻辑：
- 只认本海域「已确认」苗批，草稿/待确认与其他海域同品种苗批都不能作为来源；
- 提交收获批次/提交确认必须携带可用的海域投苗依据号，并发确认不能各占同一份苗；
- 确认时冻结来源快照，后续转区改籍不改变已办结回执的原海域与旧规格。
"""
from __future__ import annotations

import re
from typing import Any

from app.services.base import BaseModuleService
from app.services import sourcing
from app.store import store

# 会真正占用苗批、需要来源守卫的动作
CONFIRM_ACTIONS = ("提交确认", "提交收获批次")


class HarvestService(BaseModuleService):
    MODULE = "harvest"
    ENTITY = "收获批次"
    OPERATION_TERM = "提交确认"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "收获日期", "养殖区", "海域投苗依据号", "出塘规格", "总重量",
        "收购商", "质量等级", "操作员",
    ]
    REQUIRED_FIELDS = ["收获日期", "养殖区", "出塘规格"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"提交确认": "待确认", "提交收获批次": "已确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def predict_specification(self, aquafarm_zone: str) -> dict[str, Any] | None:
        """基于对应养殖区的有效鱼苗投放数据，预估出塘规格。"""
        verdict = sourcing.resolve_source(aquafarm_zone)
        if verdict.get("reason") == "zone_not_found":
            return None
        base = {
            "aquafarm": verdict.get("zone"),
            "breed": verdict.get("breed"),
            "usable": verdict.get("usable", False),
            "reason": verdict.get("reason"),
            "message": verdict.get("message", ""),
            "fry_batch": verdict.get("fry_batch"),
            "basis_no": verdict.get("basis_no"),
            "transfer": verdict.get("transfer"),
        }
        if verdict.get("blocked_by_transfer"):
            # 转区待核：预测结论照常给出，但明确标注本次确认不可用及核查人
            return {
                **base,
                "fry_id": verdict.get("fry_id"),
                "origin_zone": verdict.get("origin_zone"),
                "quarantine_no": verdict.get("quarantine_no"),
                "source_farm": verdict.get("source_farm"),
                "survival_rate": verdict["survival_rate"],
                "estimated_spec": verdict["estimated_spec"],
                "effective_density": verdict["effective_density"],
                "blocked": True,
            }
        if not verdict.get("usable"):
            # 缺少来源：明确提示，不再返回草稿推算出的规格
            return {**base, "estimated_spec": None}
        return {
            **base,
            "usable": True,
            "fry_id": verdict.get("fry_id"),
            "origin_zone": verdict.get("origin_zone"),
            "quarantine_no": verdict.get("quarantine_no"),
            "source_farm": verdict.get("source_farm"),
            "survival_rate": verdict["survival_rate"],
            "estimated_spec": verdict["estimated_spec"],
            "effective_density": verdict["effective_density"],
            "blocked": False,
        }

    def _source_snapshot(self, verdict: dict[str, Any]) -> dict[str, Any]:
        """确认时刻冻结来源，历史回执回查始终保留原 Q 号、原海域与旧规格。"""
        return {
            "basis_no": verdict.get("basis_no"),
            "fry_id": verdict.get("fry_id"),
            "zone": verdict.get("zone"),
            "origin_zone": verdict.get("origin_zone"),
            "breed": verdict.get("breed"),
            "survival_rate": verdict.get("survival_rate"),
            "estimated_spec": verdict.get("estimated_spec"),
            "quarantine_no": verdict.get("quarantine_no"),
            "source_farm": verdict.get("source_farm"),
        }

    def _guard_confirmation(
        self, entry: dict[str, Any], *, exclude_id: int | None = None
    ) -> str:
        """收获确认守卫：来源可用 + 依据号未被其他收获批次占用。"""
        zone = str(entry.get("养殖区", ""))
        verdict = sourcing.resolve_source(zone)
        basis_no = str(entry.get("海域投苗依据号", "")).strip() or verdict.get("basis_no")
        if not verdict.get("usable"):
            return verdict.get("message") or f"{zone} 缺少有效投苗来源，不能确认收获"
        if not basis_no:
            return f"{zone} 缺少海域投苗依据号，不能确认收获"
        if basis_no != verdict.get("basis_no"):
            return (
                f"选中的 {basis_no} 不是 {zone} 当前可用的投苗依据，"
                f"本区有效依据为 {verdict.get('basis_no')}"
            )
        # 并发守卫：同一份苗不能被两个养殖区/两份收获各占一次
        occupant = sourcing.basis_in_use_by_harvest(basis_no, exclude_id=exclude_id)
        if occupant is not None:
            return (
                f"海域投苗依据号 {basis_no} 已被收获批次 {occupant.get('id')} "
                f"（{occupant.get('养殖区')}，状态{occupant.get('status')}）占用，"
                "不能重复确认同一份苗"
            )
        return ""

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        errors = []
        total_weight = str(values.get("总重量", ""))
        if total_weight:
            wt = re.search(r"[\d.]+", total_weight)
            if wt and float(wt.group()) <= 0:
                errors.append("总重量必须大于0")
        spec = str(values.get("出塘规格", ""))
        if spec and not re.search(r"\d+", spec):
            errors.append("出塘规格需包含数值")
        zone = str(values.get("养殖区", ""))
        if zone and sourcing.find_zone(zone) is None:
            errors.append(f"养殖区 {zone} 未在养殖区登记中找到")
        if errors:
            return None, errors
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        rows = store.rows(self.MODULE)
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        # 来源判定与预测共用一份逻辑，登记时即写入预测关联信息
        verdict = sourcing.resolve_source(zone)
        entry["海域投苗依据号"] = str(values.get("海域投苗依据号", "")).strip() \
            or str(verdict.get("basis_no") or "")
        pred = self.predict_specification(zone)
        if pred:
            entry["_prediction"] = pred
        if verdict.get("usable"):
            entry["_source_snapshot"] = self._source_snapshot(verdict)
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = False
        rows.append(entry)
        return entry, []

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            return self._run_action(entry_id, action)

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        if action in CONFIRM_ACTIONS:
            # 提交确认与提交收获批次读取同一份来源判定，旧区在途确认在此被拦截
            guard_msg = self._guard_confirmation(entry, exclude_id=entry_id)
            if guard_msg:
                return None, guard_msg
            verdict = sourcing.resolve_source(str(entry.get("养殖区", "")))
            entry["海域投苗依据号"] = verdict["basis_no"]
            # 确认瞬间冻结来源，转区改籍后回查仍保留原 Q 号与旧规格
            entry["_source_snapshot"] = self._source_snapshot(verdict)
            entry["_prediction"] = self.predict_specification(str(entry.get("养殖区", "")))
        entry["status"] = target
        entry["pending"] = target not in ("已确认", self.STATUS_ORDER[-1])
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        return entry, f"{self.ENTITY}已{action}"
