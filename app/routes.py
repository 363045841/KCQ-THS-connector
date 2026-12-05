"""HTTP 路由层：KCQ market-data V2 协议端点。

成功与业务错误一律返回 HTTP 200，错误经 KCQ 错误信封的 code 表达
（与 KCQ 侧 SourceRouter 的解析契约一致）。
"""
from __future__ import annotations

import time

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from . import bars as bars_mod
from . import calendar as calendar_mod
from . import catalog as catalog_mod
from .envelope import fail, ok
from .errors import INVALID_REQUEST, UNSUPPORTED_CAPABILITY, http_status_for
from .market_models import CN_MARKET_MODEL, PROTOCOL_VERSION
from .upstream import ThsApiError

router = APIRouter()

V2_BASE = "/api/v2/market-data"


def _now_ms() -> int:
    """当前 UTC 毫秒。"""
    return int(time.time() * 1000)


def _get_upstream(request: Request):
    """从应用状态取上游客户端。"""
    return request.app.state.upstream


def _get_settings(request: Request):
    """从应用状态取配置。"""
    return request.app.state.settings


def _probe_capabilities() -> dict:
    """源级能力：能力必须写实，只声明日线。"""
    return {
        "instrumentTypes": ["stock", "index", "etf", "fund", "future", "option"],
        "bars": {"periods": ["D"], "adjustments": ["none", "qfq", "hfq"]},
        "aggregations": ["original"],
        "liveBars": False,
        "tradingCalendar": True,
    }


def _probe_payload(status: str, checked_at: int, **extra) -> dict:
    """探测成功包：版本、状态、市场模型与能力同源。"""
    return ok(
        {
            "protocolVersion": PROTOCOL_VERSION,
            "status": status,
            "checkedAt": checked_at,
            "marketModels": [CN_MARKET_MODEL],
            "capabilities": _probe_capabilities(),
            **extra,
        }
    )


@router.get(f"{V2_BASE}/sources/{{source_id}}/probe")
async def probe(source_id: str, request: Request):
    """探测数据源可用性并声明市场模型与能力。"""
    if source_id != catalog_mod.SOURCE_ID:
        return JSONResponse(status_code=404, content=fail(INVALID_REQUEST, "未知数据源"))

    settings = _get_settings(request)
    if not settings.has_api_key:
        return _probe_payload("degraded", _now_ms(), message="未配置 THS_API_KEY")

    upstream = _get_upstream(request)
    started = time.perf_counter()
    try:
        await upstream.get(calendar_mod.PATH_TRADING_DAYS)
    except ThsApiError as exc:
        return _probe_payload("degraded", _now_ms(), message=exc.message)
    latency = int((time.perf_counter() - started) * 1000)
    return _probe_payload("online", _now_ms(), latencyMs=latency)


@router.post(f"{V2_BASE}/instruments/search")
async def search_instruments(request: Request):
    """品种目录检索。"""
    body = await request.json()
    upstream = _get_upstream(request)
    result = await catalog_mod.search_instruments(
        upstream,
        keyword=str(body.get("keyword", "") or ""),
        limit=int(body.get("limit", 20) or 20),
        instrument_types=list(body.get("instrumentTypes") or []) or None,
    )
    return ok(result)


@router.post(f"{V2_BASE}/bars")
async def bars(request: Request):
    """K 线（仅日线）。"""
    body = await request.json()
    upstream = _get_upstream(request)
    result = await bars_mod.fetch_bars(
        upstream,
        instrument=body.get("instrument") or {},
        period=str(body.get("period", "") or ""),
        adjustment=str(body.get("adjustment", "none") or "none"),
        aggregation=str(body.get("aggregation", "original") or "original"),
        limit=int(body.get("limit", 100) or 100),
        before_timestamp=body.get("beforeTimestamp"),
        now_ms=_now_ms(),
    )
    return ok(result)


@router.post(f"{V2_BASE}/trading-calendar")
async def trading_calendar(request: Request):
    """未来交易槽位。"""
    body = await request.json()
    upstream = _get_upstream(request)
    result = await calendar_mod.fetch_trading_calendar(
        upstream,
        anchor_timestamp=int(body.get("anchorTimestamp", 0) or 0),
        count=int(body.get("count", 0) or 0),
    )
    return ok(result)


@router.post(f"{V2_BASE}/timeshare")
async def timeshare(request: Request):
    """分时：同花顺端外不提供 A 股分时。"""
    return JSONResponse(
        status_code=http_status_for(UNSUPPORTED_CAPABILITY),
        content=fail(
            UNSUPPORTED_CAPABILITY,
            "本连接器不提供分时：同花顺端外未开放 A 股分钟/分时数据",
        ),
    )


@router.get("/health/live")
async def health_live():
    """存活探针。"""
    return ok({"status": "alive"})


@router.get("/health/ready")
async def health_ready(request: Request):
    """就绪探针：报告是否已配置 key。"""
    settings = _get_settings(request)
    return ok({"status": "ready" if settings.has_api_key else "degraded"})
