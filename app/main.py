"""FastAPI app + static Genie web UI + MCP Streamable HTTP endpoint.

One process serves everything, which keeps local runs and deployment
simple:
  /            Genie web app
  /api/...     REST commerce + auth + agent API
  /mcp         MCP Streamable HTTP endpoint (per-user bearer token)
  /health      health check
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, Header, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.responses import Response

from . import agent, core
from .mcp_server import mcp

PROJECT_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = PROJECT_ROOT / "static"

core.init_db()

api = FastAPI(
    title="Twiggy Genie",
    description="Commerce backend, MCP server and Genie web agent.",
    version="1.0.0",
)

api.add_middleware(
    CORSMiddleware,
    allow_origins=os.environ.get("CORS_ORIGINS", "*").split(","),
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@api.exception_handler(core.DomainError)
async def domain_error_handler(_request: Request, exc: core.DomainError):
    return JSONResponse(
        status_code=exc.status,
        content={
            "detail": exc.message,
            "error": {"code": exc.code, "message": exc.message},
        },
    )


# --------------------------------------------------------------------------
# Request models
# --------------------------------------------------------------------------

class SignupIn(BaseModel):
    name: str
    email: str
    password: str
    address: str = ""
    city: str = "Bengaluru"
    diet: str = "nonveg"
    allergens: list[str] = []
    budget: int = 500
    lat: Optional[float] = None
    lng: Optional[float] = None


class LoginIn(BaseModel):
    email: str
    password: str


class ProfileIn(BaseModel):
    name: Optional[str] = None
    address: Optional[str] = None
    city: Optional[str] = None
    diet: Optional[str] = None
    allergens: Optional[list[str]] = None
    budget: Optional[int] = None
    lat: Optional[float] = None
    lng: Optional[float] = None


class EvalTokenIn(BaseModel):
    diet: str = "nonveg"
    allergens: list[str] = []
    city: str = "Bengaluru"
    budget: int = 500
    name: Optional[str] = None
    address: Optional[str] = None
    lat: Optional[float] = None
    lng: Optional[float] = None


class CartItemIn(BaseModel):
    dish_id: str
    quantity: int = Field(default=1, ge=1, le=50)
    extras: list[str] = []
    # True only after warning the user about a diet/allergen conflict
    # and getting their explicit yes. Closed restaurants still refuse.
    confirm_override: bool = False


class CartItemPatch(BaseModel):
    quantity: int = Field(ge=0, le=50)
    line_key: Optional[str] = None
    extras: Optional[list[str]] = None
    confirm_override: bool = False


class CartExtrasIn(BaseModel):
    extras: list[str] = []
    line_key: Optional[str] = None
    confirm_override: bool = False


class PlaceIn(BaseModel):
    confirmation_id: str
    confirm_high_value: bool = False


class ChatIn(BaseModel):
    message: str
    session_id: Optional[str] = None


class GroupIn(BaseModel):
    name: str = "Group order"


class GroupItemIn(BaseModel):
    dish_id: str
    quantity: int = Field(default=1, ge=1, le=50)
    guest_name: str = "Guest"
    confirm_override: bool = False


class GroupVoteIn(BaseModel):
    dish_id: str
    guest_name: str = "Guest"
    confirm_override: bool = False


def current_user(authorization: Optional[str] = Header(default=None)) -> dict[str, Any]:
    token = None
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    return core.user_for_token(token)


def bearer_token(authorization: Optional[str] = Header(default=None)) -> str:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return ""


# --------------------------------------------------------------------------
# Health, auth, profile, eval contract
# --------------------------------------------------------------------------

@api.get("/health")
def health():
    return {
        "ok": True,
        "service": "twiggy-genie",
        "restaurants": len(core.restaurants()),
        "dishes": len(core.dishes()),
        "mcp_endpoint": "/mcp",
    }


@api.post("/api/auth/signup", status_code=201)
def signup(body: SignupIn):
    user = core.create_user(**body.model_dump())
    return {"token": core.issue_token(user["id"]), "user": user}


@api.post("/api/auth/login")
def login(body: LoginIn):
    user, token = core.login(body.email, body.password)
    return {"token": token, "user": user}


@api.post("/api/auth/logout")
def logout(token: str = Depends(bearer_token), user: dict = Depends(current_user)):
    if token:
        core.revoke_token(token)
    return {"ok": True}


@api.get("/api/profile")
def get_profile(user: dict = Depends(current_user)):
    return user


@api.patch("/api/profile")
def patch_profile(body: ProfileIn, user: dict = Depends(current_user)):
    return core.update_profile(user["id"], body.model_dump(exclude_none=True))


@api.post("/api/eval/token")
def eval_token(body: EvalTokenIn):
    """Required contract: fresh user + bearer token usable on /mcp."""
    user, token = core.create_eval_user(body.model_dump())
    return {"token": token, "user": user, "mcp_endpoint": "/mcp"}


# --------------------------------------------------------------------------
# Commerce REST API
# --------------------------------------------------------------------------

@api.get("/api/restaurants")
def restaurants(
    query: Optional[str] = None,
    city: Optional[str] = None,
    cuisine: Optional[str] = None,
    veg_only: bool = False,
    max_price: Optional[int] = None,
    min_rating: Optional[float] = None,
    max_eta_minutes: Optional[int] = None,
    include_closed: bool = False,
    limit: int = Query(default=20, ge=1, le=100),
    user: dict = Depends(current_user),
):
    return {"restaurants": core.search_restaurants(
        user, query=query, city=city, cuisine=cuisine, veg_only=veg_only,
        max_price=max_price, min_rating=min_rating,
        max_eta_minutes=max_eta_minutes, include_closed=include_closed,
        limit=limit,
    )}


@api.get("/api/restaurants/{restaurant_id}/menu")
def menu(
    restaurant_id: str,
    query: Optional[str] = None,
    veg_only: bool = False,
    max_price: Optional[int] = None,
    safe_only: bool = False,
    limit: int = Query(default=50, ge=1, le=100),
    user: dict = Depends(current_user),
):
    return core.get_menu(
        user, restaurant_id, query=query, veg_only=veg_only,
        max_price=max_price, safe_only=safe_only, limit=limit,
    )


@api.get("/api/dishes/search")
def dishes_search(
    query: Optional[str] = None,
    city: Optional[str] = None,
    cuisine: Optional[str] = None,
    veg_only: bool = False,
    max_price: Optional[int] = None,
    min_rating: Optional[float] = None,
    max_eta_minutes: Optional[int] = None,
    min_spice: Optional[int] = None,
    max_spice: Optional[int] = None,
    limit: int = Query(default=20, ge=1, le=100),
    user: dict = Depends(current_user),
):
    return {"dishes": core.search_dishes(
        user, query=query, city=city, cuisine=cuisine, veg_only=veg_only,
        max_price=max_price, min_rating=min_rating,
        max_eta_minutes=max_eta_minutes, min_spice=min_spice,
        max_spice=max_spice, limit=limit,
    )}


@api.get("/api/cart")
def get_cart(user: dict = Depends(current_user)):
    return core.cart_view(user)


@api.post("/api/cart/items")
def add_cart_item(body: CartItemIn, user: dict = Depends(current_user)):
    return core.add_to_cart(
        user, body.dish_id, body.quantity, extras=body.extras,
        confirm_override=body.confirm_override,
    )


@api.patch("/api/cart/items/{dish_id}")
def patch_cart_item(dish_id: str, body: CartItemPatch, user: dict = Depends(current_user)):
    return core.update_cart_item(
        user, dish_id, body.quantity, line_key=body.line_key,
        extras=body.extras, confirm_override=body.confirm_override,
    )


@api.delete("/api/cart/items/{dish_id}")
def delete_cart_item(
    dish_id: str,
    line_key: Optional[str] = None,
    user: dict = Depends(current_user),
):
    return core.remove_from_cart(user, dish_id, line_key=line_key)


@api.post("/api/cart/items/{dish_id}/extras")
def set_cart_extras(
    dish_id: str, body: CartExtrasIn, user: dict = Depends(current_user)
):
    return core.set_cart_item_extras(
        user, dish_id, body.extras, line_key=body.line_key,
        confirm_override=body.confirm_override,
    )


@api.delete("/api/cart")
def delete_cart(user: dict = Depends(current_user)):
    return core.clear_cart(user)


@api.post("/api/cart/preview")
def preview(user: dict = Depends(current_user)):
    return core.preview_order(user)


@api.post("/api/cart/place")
def place(body: PlaceIn, user: dict = Depends(current_user)):
    return {"order": core.place_order(
        user, body.confirmation_id, confirm_high_value=body.confirm_high_value
    )}


@api.get("/api/orders")
def orders(user: dict = Depends(current_user)):
    return {"orders": core.list_orders(user)}


@api.get("/api/orders/{order_id}")
def order_detail(order_id: str, user: dict = Depends(current_user)):
    return core.track_order(user, order_id)


@api.post("/api/orders/{order_id}/cancel")
def order_cancel(order_id: str, user: dict = Depends(current_user)):
    return core.cancel_order(user, order_id)


@api.get("/api/orders/{order_id}/events")
async def order_events(order_id: str, user: dict = Depends(current_user)):
    # Validate ownership before opening the stream.
    core.track_order(user, order_id)

    async def stream():
        last_status = None
        for _ in range(90):  # ~3 minutes max per connection; client can reconnect
            order = core.track_order(user, order_id)
            if order["status"] != last_status:
                last_status = order["status"]
                payload = {"status": order["status"], "order": order}
                yield f"data: {json.dumps(payload)}\n\n"
                if order["status"] in {"DELIVERED", "CANCELLED"}:
                    return
            await asyncio.sleep(2)
        yield f"data: {json.dumps({'status': last_status, 'order': core.track_order(user, order_id)})}\n\n"

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@api.get("/api/suggestions")
def suggestions(user: dict = Depends(current_user)):
    from datetime import datetime, timedelta, timezone
    india_hour = (datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)).hour
    return {"suggestions": core.suggestions(user, hour=india_hour)}


# --------------------------------------------------------------------------
# Group orders (bonus)
# --------------------------------------------------------------------------

@api.post("/api/groups", status_code=201)
def create_group(body: GroupIn, user: dict = Depends(current_user)):
    return {"code": (group := core.create_group(user, body.name))["code"], "group": group}


@api.get("/api/groups/{code}")
def get_group(code: str):
    return core.get_group(code)


@api.post("/api/groups/{code}/items")
def add_group_item(code: str, body: GroupItemIn):
    return core.add_group_item(
        code, body.dish_id, body.quantity, body.guest_name,
        confirm_override=body.confirm_override,
    )


@api.post("/api/groups/{code}/votes")
def vote_group_item(code: str, body: GroupVoteIn):
    return core.vote_group_item(
        code, body.dish_id, body.guest_name,
        confirm_override=body.confirm_override,
    )


@api.delete("/api/groups/{code}/votes")
def remove_group_vote(code: str, body: GroupVoteIn):
    return core.remove_group_vote(code, body.dish_id, body.guest_name)


# --------------------------------------------------------------------------
# Genie agent
# --------------------------------------------------------------------------

@api.post("/api/agent/chat")
def agent_chat(body: ChatIn, user: dict = Depends(current_user)):
    return agent.chat(user, body.message, body.session_id)


@api.post("/api/agent/chat/stream")
async def agent_chat_stream(body: ChatIn, user: dict = Depends(current_user)):
    async def stream():
        try:
            result = agent.chat(user, body.message, body.session_id)
            for call in result["tool_calls"]:
                event = {
                    "type": "tool",
                    "name": call["name"],
                    "status": call.get("status", "ok"),
                    "summary": call.get("summary", ""),
                }
                yield f"data: {json.dumps(event)}\n\n"
                await asyncio.sleep(0.05)
            # Stream the reply word by word so the UI feels live.
            words = result["reply"].split(" ")
            for index, word in enumerate(words):
                chunk = word if index == 0 else " " + word
                yield f"data: {json.dumps({'type': 'token', 'text': chunk})}\n\n"
                await asyncio.sleep(0.01)
            yield f"data: {json.dumps({'type': 'cart', 'cart': result['cart']})}\n\n"
            if result.get("order"):
                yield f"data: {json.dumps({'type': 'order', 'order': result['order']})}\n\n"
            done = {
                "type": "done",
                "reply": result["reply"],
                "session_id": result["session_id"],
                "state": result["flags"],
                "flags": result["flags"],
                "quick_replies": result.get("quick_replies") or [],
            }
            yield f"data: {json.dumps(done)}\n\n"
        except core.DomainError as exc:
            yield f"data: {json.dumps({'type': 'error', 'message': exc.message})}\n\n"
        except Exception as exc:  # never leave the UI hanging
            yield f"data: {json.dumps({'type': 'error', 'message': str(exc)})}\n\n"

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# --------------------------------------------------------------------------
# Static UI + MCP delegation
# --------------------------------------------------------------------------

@api.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


if STATIC_DIR.exists():
    api.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

# Stateless Streamable HTTP: each request stands alone, bearer token
# identifies the user. DNS-rebinding host checks are handled by our own
# Origin check below so the same build works on any deployment hostname.
from mcp.server.transport_security import TransportSecuritySettings

mcp_app = mcp.streamable_http_app(
    streamable_http_path="/mcp",
    stateless_http=True,
    json_response=False,
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=False
    ),
)


class TwiggyASGI:
    """Route /mcp to the MCP app and everything else to FastAPI."""

    def __init__(self, fastapi_app: FastAPI, mcp_asgi_app):
        self.fastapi_app = fastapi_app
        self.mcp_app = mcp_asgi_app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            # The MCP session manager owns lifespan; DB init already ran.
            await self.mcp_app(scope, receive, send)
            return
        path = scope.get("path", "")
        if path == "/mcp" or path.startswith("/mcp/"):
            headers = {
                k.decode("latin-1").lower(): v.decode("latin-1")
                for k, v in scope.get("headers", [])
            }
            origin = headers.get("origin")
            if origin:
                # Browser requests must be same-origin; non-browser MCP
                # clients send no Origin and rely on the bearer token.
                origin_host = urlparse(origin).netloc
                if origin_host and origin_host != headers.get("host", ""):
                    response = Response(
                        json.dumps({
                            "detail": "Cross-origin MCP requests are not allowed.",
                            "error": {"code": "ORIGIN_FORBIDDEN",
                                      "message": "Cross-origin MCP requests are not allowed."},
                        }),
                        status_code=403,
                        media_type="application/json",
                    )
                    await response(scope, receive, send)
                    return
            await self.mcp_app(scope, receive, send)
            return
        await self.fastapi_app(scope, receive, send)


app = TwiggyASGI(api, mcp_app)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        app,
        host=os.environ.get("HOST", "0.0.0.0"),
        port=int(os.environ.get("PORT", "8000")),
    )
