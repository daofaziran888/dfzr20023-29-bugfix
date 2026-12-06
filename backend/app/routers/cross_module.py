"""跨模块业务数据API：养殖区关联查询、预测规格、饲料匹配、转区核验。"""
from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from app.services.aquafarm import AquafarmService
from app.services.feed_log import FeedLogService
from app.services.fry_transfer import FryTransferService
from app.services.harvest import HarvestService
from app.services import sourcing

router = APIRouter(prefix="/api/cross", tags=["跨模块业务"])

harvest_svc = HarvestService()
feed_svc = FeedLogService()
aquafarm_svc = AquafarmService()
transfer_svc = FryTransferService()


class ReceiptPayload(BaseModel):
    point_zone: str
    finished_at: str


@router.get("/harvest/predict/{zone}")
def predict_harvest_spec(zone: str) -> dict:
    """根据养殖区预估收获出塘规格（与收获确认共用来源判定）。"""
    result = harvest_svc.predict_specification(zone)
    if result is None:
        return {"ok": False, "message": f"未找到养殖区 {zone} 或对应鱼苗记录"}
    if not result.get("usable", False):
        # 缺少来源或转区待核：明确提示，不再返回草稿推算出的规格
        return {
            "ok": True,
            "prediction": result,
            "message": result.get("message", "缺少有效投苗来源"),
        }
    return {"ok": True, "prediction": result}


@router.get("/harvest/source/{zone}")
def harvest_source(zone: str) -> dict:
    """收获工作台来源核验：选中的 Q 号能否用于本次确认、待办由谁核查。"""
    verdict = sourcing.resolve_source(zone)
    return {"ok": True, "verdict": verdict}


@router.get("/fry/transfer/todos")
def transfer_todos() -> dict:
    """鱼苗转区核验待办，预测结论随查询实时同步。"""
    todos = transfer_svc.pending_todos()
    return {"ok": True, "total": len(todos), "todos": todos}


@router.post("/fry/transfer/{entry_id}/receipt")
def upload_transfer_receipt(entry_id: int, payload: ReceiptPayload) -> dict:
    """离线终端上传水面交接回执：点收海域编号 + 实际完成时刻。"""
    entry, message = transfer_svc.upload_receipt(
        entry_id, payload.point_zone, payload.finished_at)
    return {"ok": entry is not None, "message": message, "entry": entry}


@router.get("/feed/availability")
def feed_availability(feed_type: str = "") -> dict:
    if not feed_type:
        return {"ok": False, "message": "请提供饲料类型参数"}
    result = feed_svc.get_feed_availability(feed_type)
    return {"ok": True, "availability": result}


@router.get("/feed/history/{zone}")
def zone_feed_history(zone: str) -> dict:
    """查询指定养殖区的投喂历史。"""
    result = feed_svc.get_zone_feed_history(zone)
    return {"ok": True, "zone": zone, "feed_count": len(result), "feeds": result}


@router.get("/aquafarm/summary")
def aquafarm_summary() -> dict:
    """养殖区汇总信息。"""
    from app.store import store
    rows = store.rows("aquafarm")
    by_breed = {}
    for row in rows:
        breed = row.get("养殖品种", "未知")
        by_breed[breed] = by_breed.get(breed, 0) + 1
    return {
        "ok": True,
        "total_zones": len(rows),
        "confirmed": sum(1 for r in rows if r.get("status") == "已确认"),
        "by_breed": by_breed,
    }
