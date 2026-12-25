"""MCP protocol integration over real Streamable HTTP.

Starts uvicorn as a subprocess and talks to /mcp with the official MCP
Python client, exactly like Claude Desktop / Cursor / MCP Inspector.
"""

import asyncio
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parent.parent


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture(scope="module")
def server():
    port = free_port()
    tmp = tempfile.mkdtemp(prefix="twiggy-mcp-test-")
    env = {
        **os.environ,
        "TWIGGY_DB_PATH": str(Path(tmp) / "mcp.db"),
        "ORDER_STEP_SECONDS": "5",
        "NO_PROXY": "127.0.0.1,localhost",
        "no_proxy": "127.0.0.1,localhost",
    }
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app",
         "--host", "127.0.0.1", "--port", str(port)],
        cwd=ROOT, env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.time() + 30
        while time.time() < deadline:
            try:
                with httpx.Client(trust_env=False, timeout=2) as client:
                    if client.get(base + "/health").status_code == 200:
                        break
            except httpx.HTTPError:
                time.sleep(0.3)
        else:
            raise RuntimeError("server did not start")
        yield base
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


def eval_token(base: str, profile: dict) -> str:
    with httpx.Client(trust_env=False, timeout=10) as client:
        response = client.post(base + "/api/eval/token", json=profile)
        response.raise_for_status()
        return response.json()["token"]


async def mcp_session(base: str, token: str | None):
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    headers = {"Authorization": f"Bearer {token}"} if token else {}
    http_client = httpx.AsyncClient(headers=headers, trust_env=False, timeout=20)
    return streamable_http_client(base + "/mcp", http_client=http_client), ClientSession


def test_mcp_tools_guardrails_and_confirmation(server):
    token = eval_token(
        server,
        {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500},
    )

    async def run():
        transport, ClientSession = await mcp_session(server, token)
        async with transport as (read, write, *_rest):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = {t.name for t in (await session.list_tools()).tools}
                required = {
                    "search_restaurants", "get_menu", "add_to_cart", "view_cart",
                    "preview_order", "place_order", "track_order", "cancel_order",
                }
                assert required <= tools

                menu = await session.call_tool(
                    "get_menu", {"restaurant_id": "R001", "limit": 5}
                )
                assert not menu.is_error
                assert menu.structured_content["restaurant"]["id"] == "R001"

                # place_order without a valid confirmation must fail.
                bogus = await session.call_tool(
                    "place_order", {"confirmation_id": "cnf_nope"}
                )
                assert bogus.is_error

                added = await session.call_tool(
                    "add_to_cart", {"dish_id": "D0001", "quantity": 1}
                )
                assert not added.is_error
                assert added.structured_content["total"] == 343

                preview = await session.call_tool("preview_order", {})
                assert not preview.is_error
                confirmation_id = preview.structured_content["confirmation_id"]

                placed = await session.call_tool(
                    "place_order", {"confirmation_id": confirmation_id}
                )
                assert not placed.is_error
                order_id = placed.structured_content["id"]
                assert placed.structured_content["status"] == "PLACED"

                tracked = await session.call_tool(
                    "track_order", {"order_id": order_id}
                )
                assert not tracked.is_error

                # Reusing the confirmation must fail.
                await session.call_tool("add_to_cart", {"dish_id": "D0001"})
                reuse = await session.call_tool(
                    "place_order", {"confirmation_id": confirmation_id}
                )
                assert reuse.is_error

    asyncio.run(run())


def test_mcp_requires_auth_and_blocks_allergen(server):
    token = eval_token(
        server,
        {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500},
    )

    async def run():
        # No token: tool call must error, not silently succeed.
        transport, ClientSession = await mcp_session(server, None)
        async with transport as (read, write, *_rest):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool("view_cart", {})
                assert result.is_error

        # Find a peanut dish id via REST search in another profile is
        # unnecessary: D0001 is safe, so search the menu for an unsafe one.
        transport, ClientSession = await mcp_session(server, token)
        async with transport as (read, write, *_rest):
            async with ClientSession(read, write) as session:
                await session.initialize()
                dishes = await session.call_tool(
                    "search_dishes", {"query": "peanut", "limit": 5}
                )
                assert not dishes.is_error
                # Safe-only search must never return a peanut dish to this user.
                for dish in dishes.structured_content["dishes"]:
                    assert "peanut" not in dish["allergens"]
                    assert "peanut" not in dish["name"].lower()

    asyncio.run(run())


def test_mcp_multi_restaurant_and_confirm_override(server):
    token = eval_token(
        server,
        {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 2000},
    )

    async def run():
        transport, ClientSession = await mcp_session(server, token)
        async with transport as (read, write, *_rest):
            async with ClientSession(read, write) as session:
                await session.initialize()

                # Schema exposes the optional override param.
                tools = {t.name: t for t in (await session.list_tools()).tools}
                for name in ("add_to_cart", "update_cart_item"):
                    props = tools[name].input_schema["properties"]
                    assert "confirm_override" in props, name

                # Multi-restaurant cart: D0001 (R001) + D0169 (R007).
                added = await session.call_tool(
                    "add_to_cart", {"dish_id": "D0001", "quantity": 1}
                )
                assert not added.is_error
                added = await session.call_tool(
                    "add_to_cart", {"dish_id": "D0169", "quantity": 1}
                )
                assert not added.is_error
                cart = added.structured_content
                assert cart["restaurant_count"] == 2
                assert len(cart["groups"]) == 2
                assert len(cart["restaurants"]) == 2
                assert cart["delivery_fee"] == 0
                assert cart["restaurant_id"] == cart["groups"][0]["restaurant_id"]
                assert all(
                    g["delivery_fee"] == 0 for g in cart["groups"]
                )
                assert cart["items"][0]["restaurant_name"]
                assert cart["items"][0]["overridden"] is False

                # Allergen dish refused by default (D0010 has peanut).
                blocked = await session.call_tool(
                    "add_to_cart", {"dish_id": "D0010", "quantity": 1}
                )
                assert blocked.is_error
                # Diet-conflicting extra refused by default too.
                blocked_extra = await session.call_tool(
                    "update_cart_item",
                    {
                        "dish_id": "D0001", "quantity": 1,
                        "extras": ["extra_chicken"],
                    },
                )
                assert blocked_extra.is_error

                # Explicit confirm_override allows and flags it.
                allowed = await session.call_tool(
                    "add_to_cart",
                    {
                        "dish_id": "D0010", "quantity": 1,
                        "confirm_override": True,
                    },
                )
                assert not allowed.is_error
                flagged = next(
                    i for i in allowed.structured_content["items"]
                    if i["dish_id"] == "D0010"
                )
                assert flagged["overridden"] is True
                assert "peanut" in flagged["override_warning"]

                # Conflicting extra allowed only with confirm_override.
                allowed_extra = await session.call_tool(
                    "update_cart_item",
                    {
                        "dish_id": "D0001", "quantity": 1,
                        "extras": ["extra_chicken"],
                        "confirm_override": True,
                    },
                )
                assert not allowed_extra.is_error
                flagged_extra = next(
                    i for i in allowed_extra.structured_content["items"]
                    if i["dish_id"] == "D0001"
                )
                assert flagged_extra["overridden"] is True
                assert "extra chicken" in flagged_extra["override_warning"]

                # Closed restaurant refused even with override
                # (D0301 is at closed R013).
                closed = await session.call_tool(
                    "add_to_cart",
                    {"dish_id": "D0301", "confirm_override": True},
                )
                assert closed.is_error

                preview = await session.call_tool("preview_order", {})
                assert not preview.is_error
                assert preview.structured_content["restaurant_count"] >= 2
                assert any(
                    "peanut" in w
                    for w in preview.structured_content["warnings"]
                )
                placed = await session.call_tool(
                    "place_order",
                    {
                        "confirmation_id":
                            preview.structured_content["confirmation_id"]
                    },
                )
                assert not placed.is_error
                order = placed.structured_content
                assert order["restaurant_count"] >= 2
                assert len(order["groups"]) == order["restaurant_count"]
                tracked = await session.call_tool(
                    "track_order", {"order_id": order["id"]}
                )
                assert not tracked.is_error
                assert tracked.structured_content["restaurant_count"] == (
                    order["restaurant_count"]
                )

    asyncio.run(run())
