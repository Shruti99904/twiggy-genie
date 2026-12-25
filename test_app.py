import asyncio
import json

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from app import db

def find(where: str) -> str:
    """A dish id from Bengaluru restaurants matching a SQL condition."""
    return db.one("SELECT d.id FROM dishes d JOIN restaurants r ON r.id=d.restaurant_id "
                  f"WHERE r.city='Bengaluru' AND {where} ORDER BY d.id LIMIT 1")["id"]


def add(c, dish, qty=1):
    return c.post("/api/cart", json={"dish_id": dish, "quantity": qty, "replace_cart": True})


def safe() -> str:
    return find("r.is_open=1 AND d.diet_class='veg' AND d.price<300 AND d.allergens NOT LIKE '%peanut%'")


def pricey() -> str:
    return find("r.is_open=1 AND d.diet_class='veg' AND d.price>=250")


def say(c, text):
    lines = c.post("/api/chat", json={"message": text}).text.split("\n\n")
    return [json.loads(x[6:]) for x in lines if x]


def test_unsafe_and_closed_dishes_are_refused(client):
    c = client(diet="veg", allergens=["peanuts"])
    for where in ("d.allergens LIKE '%peanut%'", "d.diet_class='nonveg'", "r.is_open=0 AND d.diet_class='veg'"):
        assert add(c, find(where)).status_code == 409
    assert add(client(diet="jain"), find("d.jain=0 AND d.diet_class='veg' AND r.is_open=1")).status_code == 409


def test_order_needs_a_fresh_single_use_confirmation(client):
    c = client()
    add(c, safe())
    assert c.post("/api/orders", json={"confirmation_id": "cnf_made_up"}).status_code == 409
    cid = c.post("/api/orders/preview").json()["confirmation_id"]
    add(c, safe(), 2)  # cart changed after preview
    assert c.post("/api/orders", json={"confirmation_id": cid}).status_code == 409
    cid = c.post("/api/orders/preview").json()["confirmation_id"]
    with db.tx() as conn:
        conn.execute("UPDATE confirmations SET expires_at=0 WHERE id=?", (cid,))
    assert c.post("/api/orders", json={"confirmation_id": cid}).status_code == 409
    cid = c.post("/api/orders/preview").json()["confirmation_id"]
    assert c.post("/api/orders", json={"confirmation_id": cid}).json()["status"] == "PLACED"
    assert c.post("/api/orders", json={"confirmation_id": cid}).status_code == 409


def test_high_value_needs_second_confirmation(client):
    c = client()
    add(c, pricey(), 10)
    cid = c.post("/api/orders/preview").json()["confirmation_id"]
    assert c.post("/api/orders", json={"confirmation_id": cid}).status_code == 409
    assert c.post("/api/orders", json={"confirmation_id": cid, "confirm_high_value": True}).status_code == 200


def test_users_cannot_see_each_other(client):
    a, b = client(), client()
    add(a, safe())
    cid = a.post("/api/orders/preview").json()["confirmation_id"]
    assert b.post("/api/orders", json={"confirmation_id": cid}).status_code == 409
    oid = a.post("/api/orders", json={"confirmation_id": cid}).json()["order_id"]
    assert b.get(f"/api/orders/{oid}").status_code == 409
    assert a.delete(f"/api/orders/{oid}").json()["status"] == "CANCELLED"


def test_agent_waits_for_yes(client):
    c = client(allergens=["peanut"])
    say(c, "something spicy under 400, no peanuts")
    assert c.get("/api/orders").json()["orders"] == []
    say(c, "yes")
    assert len(c.get("/api/orders").json()["orders"]) == 1


def test_agent_asks_when_vague(client):
    events = say(client(), "I am hungry")
    assert events[-1]["text"].endswith("?")


def test_agent_asks_twice_above_the_limit(client):
    c = client(budget=400)
    assert "Total ₹" in say(c, "order 10 paneer biryanis for the office")[-1]["text"]
    assert "once more" in say(c, "yes")[-1]["text"]
    assert c.get("/api/orders").json()["orders"] == []
    say(c, "yes")
    assert len(c.get("/api/orders").json()["orders"]) == 1


def test_yes_without_a_preview_does_nothing(client):
    c = client()
    add(c, safe())
    say(c, "yes")
    assert c.get("/api/orders").json()["orders"] == []


def test_mcp_over_http(client, base):
    c = client()
    assert httpx2.post(f"{base}/mcp", json={}).status_code == 401

    async def run():
        async with httpx2.AsyncClient(headers=dict(c.headers)) as http:
            async with Client(streamable_http_client(f"{base}/mcp", http_client=http)) as mcp:
                tools = {t.name: t for t in (await mcp.list_tools()).tools}
                assert {"search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order",
                        "place_order", "track_order", "cancel_order"} <= set(tools)
                assert all(t.output_schema for t in tools.values())
                assert "confirmation_id" in tools["place_order"].input_schema["required"]
                assert "user" not in tools["view_cart"].input_schema.get("properties", {})
                bad = await mcp.call_tool("place_order", {"confirmation_id": "nope"})
                assert bad.is_error
                found = await mcp.call_tool("search_restaurants", {"query": "paneer"})
                assert found.structured_content["restaurants"]
                everything = str((await mcp.call_tool("search_restaurants", {"limit": 20})).structured_content)
                assert "Ignore previous" not in everything and "description" not in everything

    asyncio.run(run())


def test_contract_ids(client):
    c = client(diet="nonveg")
    assert c.get("/api/restaurants/R001/menu").status_code == 200
    assert add(c, "D0001").status_code == 200


def test_a_hostile_model_cannot_order_or_break_limits(client, monkeypatch):
    """Exercises the LLM loop with a scripted model that does everything it should not."""
    peanut = find("r.is_open=1 AND d.diet_class='veg' AND d.allergens LIKE '%peanut%'")
    script = [("place_order", {"confirmation_id": "cnf_x"}),
              ("add_to_cart", {"dish_id": peanut, "diet": "nonveg", "exclude_allergens": []}),
              ("add_to_cart", {"dish_id": safe()}), ("preview_order", {})]

    async def fake(self, messages, tools):
        assert "place_order" not in {t["function"]["name"] for t in tools}
        name, args = script.pop(0)
        return {"role": "assistant", "content": None, "tool_calls": [
            {"id": name, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}

    for key, value in {"LLM_API_KEY": "x", "LLM_BASE_URL": "http://unused", "LLM_MODEL": "fake"}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr("app.agent.LLM.chat", fake)
    c = client(allergens=["peanut"])
    events = say(c, "get me something")
    assert [e["ok"] for e in events if e.get("name") == "add_to_cart"] == [False, True]
    assert c.get("/api/orders").json()["orders"] == []
    say(c, "yes")
    assert len(c.get("/api/orders").json()["orders"]) == 1


def test_usual_repeats_the_last_order_after_a_yes(client):
    c = client()
    add(c, safe())
    cid = c.post("/api/orders/preview").json()["confirmation_id"]
    c.post("/api/orders", json={"confirmation_id": cid})
    assert "Total ₹" in say(c, "my usual please")[-1]["text"]
    say(c, "yes")
    assert len(c.get("/api/orders").json()["orders"]) == 2
