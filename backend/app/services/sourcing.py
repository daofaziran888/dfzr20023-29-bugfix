"""海域投苗来源判定：预测查询与收获确认共用同一份判定逻辑。

判定规则：
1. 只认「已确认」的鱼苗批次，草稿/待确认/已撤回一律不是有效来源；
2. 必须按苗批当前所在海域（海域编号）匹配，禁止只凭品种跨区串苗；
3. 转区核验通过后苗批改籍（海域编号更新、原海域编号留痕），转区待核期间
   双方都要看到同一份待办，且旧区不能再凭同一依据号完成收获确认。
"""
from __future__ import annotations

import re
from typing import Any

from app.store import store

# 转区流程未终态的状态：这些状态下苗批归属存在争议
TRANSFER_OPEN_STATUSES = ("草稿", "待核验")
TRANSFER_DONE_STATUS = "已核验"
VALID_FRY_STATUS = "已确认"


def find_zone(aquafarm_zone: str) -> dict[str, Any] | None:
    """按海域编号或记录 id 查找养殖区。"""
    if not aquafarm_zone:
        return None
    for row in store.rows("aquafarm"):
        if str(row.get("海域编号", "")) == str(aquafarm_zone) or \
                str(row.get("id", "")) == str(aquafarm_zone):
            return row
    return None


def effective_fry_batches() -> list[dict[str, Any]]:
    """有效苗批：仅已确认状态，草稿与待确认不得作为投苗来源。"""
    return [
        row for row in store.rows("fry_batch")
        if row.get("status") == VALID_FRY_STATUS
    ]


def find_fry_by_basis(basis_no: str) -> dict[str, Any] | None:
    """按海域投苗依据号定位苗批（不限状态，供转区流程内部使用）。"""
    if not basis_no:
        return None
    return next(
        (row for row in store.rows("fry_batch")
         if str(row.get("海域投苗依据号", "")) == str(basis_no)),
        None,
    )


def open_transfers_for_basis(basis_no: str) -> list[dict[str, Any]]:
    """该依据号下尚未办结的转区核验待办。"""
    if not basis_no:
        return []
    return [
        row for row in store.rows("fry_transfer")
        if str(row.get("海域投苗依据号", "")) == str(basis_no)
        and row.get("status") in TRANSFER_OPEN_STATUSES
    ]


def _parse_int(text: Any, default: int = 0) -> int:
    match = re.search(r"\d+", str(text or ""))
    return int(match.group()) if match else default


def estimate_specification(zone: dict[str, Any], fry: dict[str, Any]) -> dict[str, Any]:
    """沿用既有取数公式：有效密度 × 40 得克/尾。"""
    survival_rate = _parse_int(fry.get("存活预估"), 85) / 100
    initial_density = _parse_int(zone.get("投放密度"), 10)
    effective_density = initial_density * survival_rate
    return {
        "survival_rate": f"{int(survival_rate * 100)}%",
        "effective_density": f"{effective_density:.1f}尾/m³",
        "estimated_spec": f"约{int(effective_density * 40)}g/尾",
    }


def _same_breed_fry(breed: str) -> list[dict[str, Any]]:
    """同品种的有效苗批（用于解释为什么不能跨区借用）。"""
    return [
        row for row in effective_fry_batches()
        if str(row.get("鱼苗品种", "")) == str(breed)
    ]


def resolve_source(aquafarm_zone: str) -> dict[str, Any]:
    """来源判定主入口，预测查询与收获确认共用。

    返回结构稳定：usable 表示该海域当前能否完成收获确认；
    reason 给出机器可读原因，message 给出页面可直接展示的说明。
    """
    zone = find_zone(aquafarm_zone)
    if zone is None:
        return {
            "usable": False,
            "reason": "zone_not_found",
            "message": f"未找到养殖区 {aquafarm_zone}",
            "zone": None,
        }

    zone_no = str(zone.get("海域编号", ""))
    breed = str(zone.get("养殖品种", ""))
    # 关键修复：海域 + 已确认双重过滤，杜绝跨区串苗和草稿来源
    located = [
        row for row in effective_fry_batches()
        if str(row.get("海域编号", "")) == zone_no
    ]

    if not located:
        # 区分：同品种苗批存在但属于别的海域（串苗风险）vs 完全无来源
        others = [
            row for row in _same_breed_fry(breed)
            if str(row.get("海域编号", "")) != zone_no
        ]
        if others:
            other_zones = "、".join(
                sorted({str(r.get("海域编号", "未分配海域")) for r in others})
            )
            other_basis = "、".join(
                str(r.get("海域投苗依据号", "")) for r in others
            )
            message = (
                f"{zone_no} 缺少有效投苗来源：同品种苗批 {other_basis} "
                f"归属 {other_zones}，不能跨区串用"
            )
        else:
            draft_count = sum(
                1 for row in store.rows("fry_batch")
                if str(row.get("海域编号", "")) == zone_no
                and row.get("status") != VALID_FRY_STATUS
            )
            if draft_count:
                message = (
                    f"{zone_no} 的鱼苗批次尚未确认（草稿/待确认），"
                    "不能作为收获来源，请先在鱼苗投放完成确认"
                )
            else:
                message = f"{zone_no} 缺少有效投苗来源，无法预估出塘规格"
        return {
            "usable": False,
            "reason": "source_missing",
            "message": message,
            "zone": zone_no,
            "breed": breed,
            "fry_batch": None,
        }

    # 同一海域理论上只保留一份在养苗批；取最新投放日期的一份
    fry = max(located, key=lambda r: str(r.get("投放日期", "")))
    basis_no = str(fry.get("海域投苗依据号", ""))
    spec = estimate_specification(zone, fry)
    result: dict[str, Any] = {
        "usable": True,
        "reason": "ok",
        "message": "",
        "zone": zone_no,
        "breed": breed,
        "fry_batch": fry.get("检疫编号"),
        "fry_id": fry.get("id"),
        "basis_no": basis_no,
        "origin_zone": str(fry.get("原海域编号", "") or zone_no),
        "quarantine_no": fry.get("检疫编号"),
        "source_farm": fry.get("来源苗场"),
        "quantity": fry.get("投放数量"),
        **spec,
    }

    # 转区待核：苗场已点收但确认回报未抵达时，旧区在途确认必须被拦下。
    # 预测结论仍按在养苗批给出（页面要能看到 320g 预估），仅把确认置为不可用。
    pending = open_transfers_for_basis(basis_no)
    if pending:
        transfer = pending[0]
        checker = str(transfer.get("核验人", "")).strip() or "转区核验查询人"
        point_zone = str(transfer.get("点收海域编号", "")).strip()
        done_at = str(transfer.get("实际完成时刻", "")).strip()
        result["blocked_by_transfer"] = True
        if point_zone and done_at:
            # 离线终端已上传交接前点收海域与实际完成时刻，等待核验改籍
            result["usable"] = False
            result["reason"] = "transfer_receipt_pending_verify"
            result["message"] = (
                f"苗批 {basis_no} 已在 {point_zone} 于 {done_at} 完成水面点收，"
                f"转区依据 {transfer.get('转区依据号')} 待核验；"
                f"原海域 {transfer.get('原海域编号')} 不能再凭该依据确认收获，"
                f"请由{checker}补证并完成转区核验"
            )
        else:
            result["usable"] = False
            result["reason"] = "transfer_in_flight"
            result["message"] = (
                f"苗批 {basis_no} 存在未办结的转区核验待办"
                f"（{transfer.get('转区依据号')}：{transfer.get('原海域编号')} → "
                f"{transfer.get('转入海域编号')}），交接点收回执尚未抵达；"
                f"旧区在途确认暂停，请由{checker}继续核查"
            )
        result["transfer"] = {
            "id": transfer.get("id"),
            "转区依据号": transfer.get("转区依据号"),
            "原海域编号": transfer.get("原海域编号"),
            "转入海域编号": transfer.get("转入海域编号"),
            "点收海域编号": point_zone,
            "实际完成时刻": done_at,
            "核验人": checker,
            "status": transfer.get("status"),
        }
    return result


def basis_in_use_by_harvest(basis_no: str, *, exclude_id: int | None = None) -> dict[str, Any] | None:
    """并发守卫：该依据号是否已被提交/确认中的收获批次占用。

    草稿尚未进入确认流程，不构成占用，避免遗留草稿永久堵住真实确认；
    已撤回记录同样释放依据号。
    """
    if not basis_no:
        return None
    occupying_statuses = ("待确认", "已确认")
    for row in store.rows("harvest"):
        if exclude_id is not None and row.get("id") == exclude_id:
            continue
        if str(row.get("海域投苗依据号", "")) != str(basis_no):
            continue
        if row.get("status") in occupying_statuses:
            return row
    return None
