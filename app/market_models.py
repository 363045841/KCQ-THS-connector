"""THS 连接器 v2 市场模型：A 股与期货市场同一套日界、口径与页上限。"""

from __future__ import annotations

from .protocol_models import BarAggregation, MarketModel

PROTOCOL_VERSION = "2"

# THS 只提供 A 股/指数/ETF/期货日线；口径固定 original。
CN_MARKET_MODEL = MarketModel.model_validate(
    {
        "id": "CN",
        "timeZone": "Asia/Shanghai",
        "dayBoundary": {"time": "00:00", "zone": "Asia/Shanghai"},
        "sessions": [{"open": 570, "close": 690}, {"open": 780, "close": 900}],
        "slotMinutes": 1,
        "defaultAggregation": BarAggregation.original,
        "supportedAggregations": [BarAggregation.original],
        "pageLimit": 1000,
        "tradingDays": [1, 2, 3, 4, 5],
    }
)
