"""Connector 网络配置控制面与连通性测试（同花顺连接器）。

只允许本机访问；配置持久化在 `<data_root>/network.json`，保存后重置上游客户端
让下一次请求按新代理创建连接。
"""
from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from .connector_network import NetworkManager, parse_config
from .envelope import fail, ok
from .upstream import test_network_egress
from .errors import ACCESS_DENIED, INTERNAL, INVALID_REQUEST, http_status_for

NETWORK_PATH = "/api/v2/connector/network"
NETWORK_TEST_PATH = f"{NETWORK_PATH}/test"


def _is_loopback_address(host: str | None) -> bool:
    return host in ("127.0.0.1", "::1", "localhost")


def _is_loopback_host(host_header: str | None) -> bool:
    if not host_header:
        return False
    host = host_header
    if host.startswith("["):
        host = host[1 : host.find("]")] if "]" in host else host
    elif host.count(":") == 1:
        host = host.rsplit(":", 1)[0]
    return host.lower() in ("localhost", "127.0.0.1", "::1")


def _is_loopback_origin(origin: str | None) -> bool:
    if not origin:
        return True
    parsed = urlsplit(origin)
    if parsed.scheme not in ("http", "https"):
        return False
    return (parsed.hostname or "").lower() in ("localhost", "127.0.0.1", "::1")


def _guard(request: Request) -> JSONResponse | None:
    client = request.client.host if request.client else None
    if (
        not _is_loopback_address(client)
        or not _is_loopback_host(request.headers.get("host"))
        or not _is_loopback_origin(request.headers.get("origin"))
    ):
        return JSONResponse(status_code=403, content=fail(ACCESS_DENIED, "控制接口只允许本机访问"))
    return None


def create_network_router() -> APIRouter:
    """控制面路由；manager 与 upstream 从 app.state 读取。"""
    router = APIRouter()

    @router.get(NETWORK_PATH)
    async def get_network(request: Request) -> Any:
        denied = _guard(request)
        if denied is not None:
            return denied
        manager: NetworkManager = request.app.state.network
        return ok(manager.config)

    @router.put(NETWORK_PATH)
    async def put_network(request: Request) -> Any:
        denied = _guard(request)
        if denied is not None:
            return denied
        manager: NetworkManager = request.app.state.network
        try:
            raw = await request.json()
        except ValueError:
            return JSONResponse(
                status_code=http_status_for(INVALID_REQUEST),
                content=fail(INVALID_REQUEST, "请求体不是合法 JSON"),
            )
        try:
            manager.update(raw)
        except ValueError as exc:
            return JSONResponse(
                status_code=http_status_for(INVALID_REQUEST),
                content=fail(INVALID_REQUEST, str(exc)),
            )
        except OSError as exc:
            return JSONResponse(
                status_code=http_status_for(INTERNAL),
                content=fail(INTERNAL, str(exc)),
            )
        await request.app.state.upstream.reset()
        return Response(status_code=204)

    @router.post(NETWORK_TEST_PATH)
    async def test_network(request: Request) -> Any:
        denied = _guard(request)
        if denied is not None:
            return denied
        manager: NetworkManager = request.app.state.network
        try:
            raw = await request.json()
            config = parse_config(raw)
        except ValueError as exc:
            return JSONResponse(
                status_code=http_status_for(INVALID_REQUEST),
                content=fail(INVALID_REQUEST, str(exc)),
            )
        base_url = request.app.state.settings.base_url
        return ok(await test_network_egress(manager, config, base_url))

    return router
