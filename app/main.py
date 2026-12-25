"""One ASGI app: REST commerce API, auth, Genie chat (SSE), live tracking and the MCP endpoint."""
import asyncio
import json
import os
import secrets
import time
from collections import defaultdict
from pathlib import Path

from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, StreamingResponse
from starlette.routing import Route

from . import agent, auth, commerce, db, seed
from .mcp_server import mcp

STATIC = Path(__file__).parent / "static"
_hits: dict[str, list[float]] = defaultdict(list)

DEMO_USERS = [
    ("veg@demo.twiggy", "demo-pass-123", {"diet": "veg", "allergens": ["peanut"], "budget": 500}),
    ("nonveg@demo.twiggy", "demo-pass-123", {"diet": "nonveg", "allergens": [], "budget": 800}),
]


class APIError(Exception):
    def __init__(self, status: int, message: str):
        self.status, self.message = status, message


def limit(request: Request, bucket: str, per_minute: int, who=None) -> None:
    key = f"{bucket}:{who or (request.client.host if request.client else '-')}"
    now = time.time()
    _hits[key] = [t for t in _hits[key] if t > now - 60]
    if len(_hits[key]) >= per_minute:
        raise APIError(429, "Too many requests, try again in a minute.")
    _hits[key].append(now)


def current_user(request: Request):
    user = auth.user_for(request.headers.get("authorization"))
    if not user:
        raise APIError(401, "Sign in first.")
    return user


async def body(request: Request) -> dict:
    try:
        data = await request.json()
    except ValueError:
        raise APIError(400, "Body must be JSON.")
    if not isinstance(data, dict):
        raise APIError(400, "Body must be a JSON object.")
    return data


def api(fn):
    async def handler(request: Request):
        try:
            result = await fn(request)
            return result if isinstance(result, (StreamingResponse, FileResponse)) else JSONResponse(result)
        except APIError as e:
            return JSONResponse({"error": e.message}, status_code=e.status)
        except commerce.CommerceError as e:
            return JSONResponse({"error": str(e)}, status_code=409)
        except (ValueError, TypeError) as e:
            return JSONResponse({"error": str(e)}, status_code=400)
    return handler


@api
async def index(request):
    return FileResponse(STATIC / "index.html")


@api
async def health(request):
    return {"ok": True, "agent_mode": agent.mode()}


@api
async def cities(request):
    return {"cities": auth.cities()}


@api
async def signup(request):
    limit(request, "signup", 10)
    data = await body(request)
    uid = auth.create_user(str(data.get("email", "")), str(data.get("password", "")), data)
    return {"token": auth.issue_token(uid)}


@api
async def login(request):
    limit(request, "login", 10)
    data = await body(request)
    token = auth.login(str(data.get("email", "")), str(data.get("password", "")))
    if not token:
        raise APIError(401, "Wrong email or password.")
    return {"token": token}


@api
async def eval_token(request):
    limit(request, "eval", 300)
    data = await body(request)
    uid = auth.create_user(f"eval-{secrets.token_hex(8)}@eval.local", secrets.token_urlsafe(16), data)
    return {"token": auth.issue_token(uid)}


@api
async def profile(request):
    user = current_user(request)
    if request.method == "PUT":
        auth.update_profile(user["id"], await body(request))
        agent.SESSIONS.pop(user["id"], None)
        user = current_user(request)
    return {"email": user["email"], "address": user["address"], "city": user["city"], "diet": user["diet"],
            "allergens": json.loads(user["allergens"]), "budget": user["budget"]}


@api
async def restaurants(request):
    q = request.query_params
    num = lambda k, f=int: f(q[k]) if q.get(k) else None
    return {"restaurants": commerce.search(
        current_user(request), q.get("q"), q.get("cuisine"), None, "veg" if q.get("veg") == "true" else None,
        None, num("max_price"), num("min_rating", float), num("max_eta_min"), limit=num("limit") or 8)}


@api
async def menu(request):
    return commerce.menu(current_user(request), request.path_params["id"])


@api
async def cart(request):
    user = current_user(request)
    if request.method == "POST":
        d = await body(request)
        return commerce.add_to_cart(user, str(d.get("dish_id", "")), int(d.get("quantity", 1)),
                                    bool(d.get("replace_cart", False)))
    return commerce.view_cart(user)


@api
async def preview(request):
    return commerce.preview_order(current_user(request))


@api
async def orders(request):
    user = current_user(request)
    if request.method == "POST":
        d = await body(request)
        return commerce.place_order(user, str(d.get("confirmation_id", "")), d.get("confirm_high_value") is True)
    return {"orders": commerce.history(user, 20)}


@api
async def order(request):
    user, oid = current_user(request), request.path_params["id"]
    if request.method == "DELETE":
        return commerce.cancel_order(user, oid)
    return commerce.track_order(user, oid)


def sse(generator):
    async def stream():
        try:
            async for event in generator:
                yield f"data: {json.dumps(event)}\n\n"
        except Exception as e:  # the stream has already started, so report the failure inside it
            print("stream error:", repr(e))
            yield f"data: {json.dumps({'type': 'error', 'text': 'Something went wrong. Please try again.'})}\n\n"
    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@api
async def chat(request):
    user = current_user(request)
    limit(request, "chat", 30, user["id"])
    message = str((await body(request)).get("message", "")).strip()[:1000]
    if not message:
        raise APIError(400, "Type a message.")
    base = os.getenv("SELF_URL", f"http://127.0.0.1:{os.getenv('PORT', '8000')}")
    return sse(agent.respond(user, message, base))


@api
async def track_stream(request):
    user, oid = current_user(request), request.path_params["id"]
    commerce.track_order(user, oid)

    async def updates():
        last = None
        while True:
            o = commerce.track_order(user, oid)
            if o["status"] != last:
                last = o["status"]
                yield {"type": "status", "order_id": oid, "status": last}
            if last in ("DELIVERED", "CANCELLED"):
                return
            await asyncio.sleep(2)

    return sse(updates())


class RequireToken:
    """401 for /mcp without a valid bearer token. Tools check again per call."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].rstrip("/") == "/mcp":
            headers = dict(scope["headers"])
            if not auth.user_for(headers.get(b"authorization", b"").decode("latin-1")):
                response = JSONResponse({"error": "invalid_token"}, 401, {"WWW-Authenticate": "Bearer"})
                return await response(scope, receive, send)
        await self.app(scope, receive, send)


def create_app():
    print("seeded from", seed.load())
    for email, password, profile_ in DEMO_USERS:
        if not db.one("SELECT 1 FROM users WHERE email=?", email):
            auth.create_user(email, password, {"address": "Demo address", "city": "Bengaluru", **profile_})
    mcp_app = mcp.streamable_http_app(
        stateless_http=True, json_response=True, host="0.0.0.0",
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
    routes = [
        Route("/", index), Route("/health", health), Route("/api/cities", cities),
        Route("/api/signup", signup, methods=["POST"]), Route("/api/login", login, methods=["POST"]),
        Route("/api/eval/token", eval_token, methods=["POST"]),
        Route("/api/profile", profile, methods=["GET", "PUT"]),
        Route("/api/restaurants", restaurants), Route("/api/restaurants/{id}/menu", menu),
        Route("/api/cart", cart, methods=["GET", "POST"]),
        Route("/api/orders/preview", preview, methods=["POST"]),
        Route("/api/orders", orders, methods=["GET", "POST"]),
        Route("/api/orders/{id}", order, methods=["GET", "DELETE"]),
        Route("/api/orders/{id}/stream", track_stream),
        Route("/api/chat", chat, methods=["POST"]),
        *mcp_app.routes,
    ]
    app = Starlette(routes=routes, lifespan=mcp_app.router.lifespan_context)
    return RequireToken(app)
