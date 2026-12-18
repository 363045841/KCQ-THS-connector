"""HTTP 路由层：KCQ market-data V2 协议端点。

成功与业务错误统一返回 HTTP 200，由协议信封的 data / code 区分；
请求与响应 DTO 使用 Schema 生成的 Pydantic 模型。
"""
from __future__ import annotations

import time
from typing import TypeVar

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ValidationError

from . import bars as bars_mod
from . import calendar as calendar_mod
from . import catalog as catalog_mod
from .envelope import fail, ok
from .errors import INVALID_REQUEST, UNSUPPORTED_CAPABILITY, http_status_for
from .market_models import CN_MARKET_MODEL, PROTOCOL_VERSION
from .protocol_models import (
    BarsData,
    BarsRequest,
    InstrumentSearchData,
    InstrumentSearchRequest,
    MarketDataStatus,
    ProbeData,
    SourceCapabilities,
    TradingCalendarData,
    TradingCalendarRequest,
)
from .upstream import ThsApiError

router = APIRouter()

V2_BASE = "/api/v2/market-data"

ModelT = TypeVar("ModelT", bound=BaseModel)


def _now_ms() -> int:
    """当前 UTC 毫秒。"""
    return int(time.time() * 1000)


def _get_upstream(request: Request):
    """从应用状态取上游客户端。"""
    return request.app.state.upstream


def _get_settings(request: Request):
    """从应用状态取配置。"""
    return request.app.state.settings


async def _parse_model(request: Request, model_cls: type[ModelT]) -> tuple[ModelT | None, JSONResponse | None]:
    """按生成契约校验请求体，失败映射为 INVALID_REQUEST 错误信封。"""
    try:
        body = await request.json()
        return model_cls.model_validate(body), None
    except (ValueError, ValidationError) as exc:
        return None, JSONResponse(status_code=400, content=fail(INVALID_REQUEST, str(exc)))


def _probe_capabilities() -> SourceCapabilities:
    """源级能力声明：THS 仅日线，无实时 K 线与分时。"""
    return SourceCapabilities.model_validate(
        {
            "instrumentTypes": ["stock", "index", "etf", "fund", "future", "option"],
            "bars": {"periods": [bars_mod.SUPPORTED_PERIOD], "adjustments": ["none", "qfq", "hfq"]},
            "aggregations": ["original"],
            "liveBars": False,
            "timeShare": False,
        }
    )


def _probe_payload(
    status: MarketDataStatus, checked_at: int, message: str | None = None
) -> dict:
    """按协议 ProbeData 模型构造探测响应。"""
    payload: dict = {
        "protocolVersion": PROTOCOL_VERSION,
        "status": status,
        "checkedAt": checked_at,
        "marketModels": [CN_MARKET_MODEL],
        "capabilities": _probe_capabilities(),
    }
    if message is not None:
        payload["message"] = message
    return ok(ProbeData.model_validate(payload))


@router.get(f"{V2_BASE}/sources/{{source_id}}/probe")
async def probe(source_id: str, request: Request):
    """探测数据源可用性与市场模型。"""
    if source_id != catalog_mod.SOURCE_ID:
        return JSONResponse(status_code=404, content=fail(INVALID_REQUEST, "未知数据源"))

    settings = _get_settings(request)
    if not settings.has_api_key:
        return _probe_payload(MarketDataStatus.degraded, _now_ms(), "未配置 THS_API_KEY")

    upstream = _get_upstream(request)
    try:
        await upstream.get(calendar_mod.PATH_TRADING_DAYS)
    except ThsApiError as exc:
        return _probe_payload(MarketDataStatus.degraded, _now_ms(), exc.message)
    return _probe_payload(MarketDataStatus.online, _now_ms())


@router.post(f"{V2_BASE}/instruments/search")
async def search_instruments(request: Request):
    """品种目录搜索。"""
    req, error = await _parse_model(request, InstrumentSearchRequest)
    if error is not None:
        return error
    assert req is not None
    upstream = _get_upstream(request)
    result = await catalog_mod.search_instruments(
        upstream,
        keyword=req.keyword,
        limit=req.limit,
        instrument_types=(
            [item.value for item in req.instrumentTypes] if req.instrumentTypes else None
        ),
    )
    return ok(InstrumentSearchData.model_validate(result))


@router.post(f"{V2_BASE}/bars")
async def bars(request: Request):
    """K 线（仅日线）。"""
    req, error = await _parse_model(request, BarsRequest)
    if error is not None:
        return error
    assert req is not None
    upstream = _get_upstream(request)
    instrument = {
        "id": req.instrument.id,
        "providerRef": req.instrument.providerRef.root,
    }
    result = await bars_mod.fetch_bars(
        upstream,
        instrument=instrument,
        period=req.period.root,
        adjustment=req.adjustment.value,
        aggregation=req.aggregation.value,
        limit=req.limit,
        before_timestamp=req.beforeTimestamp,
        now_ms=_now_ms(),
    )
    return ok(BarsData.model_validate(result))


@router.post(f"{V2_BASE}/trading-calendar")
async def trading_calendar(request: Request):
    """未来交易日历槽位。"""
    req, error = await _parse_model(request, TradingCalendarRequest)
    if error is not None:
        return error
    assert req is not None
    upstream = _get_upstream(request)
    result = await calendar_mod.fetch_trading_calendar(
        upstream,
        anchor_timestamp=req.anchorTimestamp,
        count=req.count,
    )
    return ok(TradingCalendarData.model_validate(result))


@router.post(f"{V2_BASE}/timeshare")
async def timeshare(request: Request):
    """分时：同花顺暂不提供 A 股分时。"""
    return JSONResponse(
        status_code=http_status_for(UNSUPPORTED_CAPABILITY),
        content=fail(
            UNSUPPORTED_CAPABILITY,
            "分时不受支持：同花顺侧尚未接入 A 股分时数据",
        ),
    )


@router.get("/health/live")
async def health_live():
    """进程探活。"""
    return ok({"status": "alive"})


@router.get("/health/ready")
async def health_ready(request: Request):
    """依赖探活：检查是否已配置 API key。"""
    settings = _get_settings(request)
    return ok({"status": "ready" if settings.has_api_key else "degraded"})
