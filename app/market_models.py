"""THS 连接器的 v2 市场模型：A 股日线市场，一处声明日界、口径、页上限。"""

from __future__ import annotations

PROTOCOL_VERSION = "2"

# THS 只提供 A 股/指数/ETF/基金的日线；交易日按北京自然日，口径固定 original。
CN_MARKET_MODEL = {
    "id": "CN",
    "timeZone": "Asia/Shanghai",
    "dayBoundary": {"time": "00:00", "zone": "Asia/Shanghai"},
    "sessions": [{"open": 570, "close": 690}, {"open": 780, "close": 900}],
    "slotMinutes": 1,
    "defaultAggregation": "original",
    "supportedAggregations": ["original"],
    "pageLimit": 1000,
    "tradingDays": [1, 2, 3, 4, 5],
}
