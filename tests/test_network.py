"""Connector 网络配置：契约校验、环境变量解析与控制面热应用。"""
from __future__ import annotations

import json
import socket
from pathlib import Path

import httpx
import pytest

from app.connector_network import (
    NetworkManager,
    parse_config,
    read_config,
    resolve_proxy_url,
    write_config,
)


def test_parse_config_matrix():
    valid = [
        ({"mode": "direct"}, {"mode": "direct"}),
        ({"mode": "environment"}, {"mode": "environment"}),
        (
            {"mode": "manual", "proxy": {"scheme": "http", "host": "127.0.0.1", "port": 7890}},
            {"mode": "manual", "proxy": {"scheme": "http", "host": "127.0.0.1", "port": 7890}},
        ),
    ]
    for raw, expected in valid:
        assert parse_config(raw) == expected
    invalid = [
        None,
        {},
        {"mode": "system"},
        {"mode": "direct", "proxy": None},
        {"mode": "manual"},
        {"mode": "manual", "proxy": {"scheme": "https", "host": "h", "port": 1}},
        {"mode": "manual", "proxy": {"scheme": "http", "host": "", "port": 1}},
        {"mode": "manual", "proxy": {"scheme": "http", "host": "h/x", "port": 1}},
        {"mode": "manual", "proxy": {"scheme": "http", "host": "h", "port": 0}},
        {"mode": "manual", "proxy": {"scheme": "http", "host": "h", "port": 1, "x": 1}},
    ]
    for raw in invalid:
        with pytest.raises(ValueError):
            parse_config(raw)


def test_config_file_roundtrip(tmp_path: Path):
    assert read_config(tmp_path) == {"mode": "direct"}
    manual = {"mode": "manual", "proxy": {"scheme": "http", "host": "127.0.0.1", "port": 7890}}
    assert write_config(tmp_path, manual) == manual
    assert read_config(tmp_path) == manual
    (tmp_path / "network.json").write_text("{", encoding="utf-8")
    with pytest.raises(ValueError):
        read_config(tmp_path)


@pytest.mark.parametrize(
    ("config", "env", "expected"),
    [
        ({"mode": "direct"}, {"HTTPS_PROXY": "http://127.0.0.1:9"}, None),
        (
            {"mode": "manual", "proxy": {"scheme": "socks5", "host": "127.0.0.1", "port": 1080}},
            {},
            "socks5h://127.0.0.1:1080",
        ),
        ({"mode": "environment"}, {"HTTPS_PROXY": "http://127.0.0.1:7890"}, "http://127.0.0.1:7890"),
        ({"mode": "environment"}, {"HTTP_PROXY": "http://127.0.0.1:7890"}, "http://127.0.0.1:7890"),
        (
            {"mode": "environment"},
            {"HTTPS_PROXY": "http://127.0.0.1:7890", "NO_PROXY": ".aicubes.cn"},
            None,
        ),
        ({"mode": "environment"}, {"HTTPS_PROXY": "ftp://127.0.0.1:21"}, "error"),
    ],
)
def test_resolve_proxy_matrix(config, env, expected):
    target = "https://fuyao.aicubes.cn/health"
    if expected == "error":
        with pytest.raises(ValueError):
            resolve_proxy_url(config, target, env)
    else:
        assert resolve_proxy_url(config, target, env) == expected


@pytest.mark.asyncio
async def test_control_api_persists_and_resets_upstream(app, settings, fake_upstream, tmp_path):
    from app.connector_network import NetworkManager

    app.state.network = NetworkManager(Path(settings.data_root))
    app.state.settings = settings
    app.state.upstream = fake_upstream
    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 12345))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8092") as client:
        initial = await client.get("/api/v2/connector/network")
        assert initial.status_code == 200
        assert initial.json()["data"] == {"mode": "direct"}

        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        closed_port = listener.getsockname()[1]
        listener.close()
        manual = {
            "mode": "manual",
            "proxy": {"scheme": "http", "host": "127.0.0.1", "port": closed_port},
        }
        saved = await client.put("/api/v2/connector/network", json=manual)
        assert saved.status_code == 204
        assert saved.content == b""
        assert fake_upstream.resets == 1
        assert json.loads((tmp_path / "network.json").read_text(encoding="utf-8")) == manual

        bad = await client.put(
            "/api/v2/connector/network",
            json={"mode": "direct", "proxy": {"scheme": "http", "host": "h", "port": 1}},
        )
        assert bad.status_code == 400
        assert bad.json()["error"]["code"] == "INVALID_REQUEST"

        tested = await client.post("/api/v2/connector/network/test", json=manual)
        assert tested.status_code == 200
        assert tested.json()["data"]["status"] == "failed"
        assert tested.json()["data"]["stage"] == "proxy-connect"
        assert fake_upstream.resets == 1
