"""鱼苗投放领域服务：存活率预估计算、检疫校验与海域投苗依据号管理。"""
from __future__ import annotations

import re
from typing import Any

from app.services.base import BaseModuleService
from app.services import sourcing
from app.store import store


class FryBatchService(BaseModuleService):
    MODULE = "fry_batch"
    ENTITY = "鱼苗批次"
    OPERATION_TERM = "提交确认"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "鱼苗品种", "投放数量", "来源苗场", "检疫编号", "海域投苗依据号",
        "海域编号", "原海域编号", "投放日期", "负责人", "存活预估",
    ]
    REQUIRED_FIELDS = ["鱼苗品种", "投放数量", "来源苗场"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"提交确认": "待确认", "提交鱼苗批次": "已确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    # 不同品种基准存活率
    BASE_SURVIVAL_RATES = {
        "大黄鱼": 0.85,
        "海鲈鱼": 0.88,
        "真鲷": 0.78,
        "石斑鱼": 0.75,
        "鲍鱼": 0.68,
    }

    def estimate_survival(self, breed: str, quantity: int, fry_source: str) -> str:
        """根据品种、数量和苗场来源预估存活率。"""
        base_rate = self.BASE_SURVIVAL_RATES.get(breed, 0.80)
        # 投放量越大存活率微调
        if quantity > 30000:
            base_rate -= 0.05
        elif quantity < 10000:
            base_rate += 0.03
        # 来源苗场质量影响
        quality_sources = {"宁德育苗中心", "舟山水产研究所", "海南热带苗场"}
        if fry_source in quality_sources:
            base_rate += 0.02
        return f"{max(0.60, min(0.95, base_rate)):.0%}"

    def _next_basis_no(self, rows: list[dict[str, Any]]) -> str:
        """海域投苗依据号按 Q+两位序号 顺序发放，全局唯一。"""
        max_seq = 0
        for row in rows:
            match = re.fullmatch(r"Q(\d+)", str(row.get("海域投苗依据号", "")))
            if match:
                max_seq = max(max_seq, int(match.group(1)))
        return f"Q{max_seq + 1:02d}"

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        errors = []
        qty_val = values.get("投放数量", 0)
        try:
            qty = int(qty_val)
            if qty <= 0:
                errors.append("投放数量必须大于0")
            if qty > 500000:
                errors.append("单批次投放数量不宜超过50万尾")
        except (ValueError, TypeError):
            errors.append("投放数量需为有效整数")
        # 检疫编号格式: FRY-XX-日期码
        cert = str(values.get("检疫编号", ""))
        if cert and not re.match(r"^FRY-[A-Z]{2,4}-\d{6,8}$", cert):
            errors.append("检疫编号格式应为FRY-XX-日期码")
        rows = store.rows(self.MODULE)
        basis_no = str(values.get("海域投苗依据号", "")).strip()
        if basis_no:
            if not re.fullmatch(r"Q\d{2,}", basis_no):
                errors.append("海域投苗依据号格式应为Q加两位以上序号，如Q91")
            elif any(str(row.get("海域投苗依据号", "")) == basis_no for row in rows):
                errors.append(f"海域投苗依据号 {basis_no} 已被其他苗批占用")
        zone_no = str(values.get("海域编号", "")).strip()
        if zone_no and sourcing.find_zone(zone_no) is None:
            errors.append(f"投放海域 {zone_no} 未在养殖区登记中找到")
        if errors:
            return None, errors
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        # 自动计算存活预估
        breed = str(values.get("鱼苗品种", ""))
        source = str(values.get("来源苗场", ""))
        est = self.estimate_survival(breed, int(qty_val), source)
        values["存活预估"] = est
        if not basis_no:
            basis_no = self._next_basis_no(rows)
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        entry["海域投苗依据号"] = basis_no
        entry["海域编号"] = zone_no
        entry["原海域编号"] = str(values.get("原海域编号", "")).strip()
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = est < "70%"
        rows.append(entry)
        return entry, []
