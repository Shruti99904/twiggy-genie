"""The commerce service: search, carts, the confirmation flow and the order simulator.

REST routes and MCP tools are both thin wrappers over these functions, so every rule lives here once.
"""
import hashlib
import json
import math
import os
import secrets
import time
from datetime import datetime, timedelta, timezone

from . import db
from .guardrails import HIGH_VALUE_LIMIT, clean_text, norm_allergens, stricter_diet, violations

IST = timezone(timedelta(hours=5, minutes=30))
STAGES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
SPEED_KMPH = 20


DESSERTS = ("gulab jamun", "rasmalai", "brownie", "fruit custard", "chikki")
# Words people use that are not part of any dish name.
CATEGORIES = {
    "dessert": DESSERTS,
    "chinese": ("noodles", "manchurian", "schezwan", "kung pao", "chilli paneer"),
    "light": ("salad", "idli", "khichdi", "upma", "sprouts", "lemon rice", "masala dosa"),
    "meal": ("thali", "biryani", "rice", "dosa", "paneer", "dal ", "khichdi", "chole", "pav bhaji", "paratha",
             "noodles", "chicken", "idli", "upma", "rogan"),
}


class CommerceError(Exception):
    pass


def confirmation_ttl() -> int:
    return int(os.getenv("CONFIRMATION_TTL_SECONDS", "300"))


def step_seconds() -> int:
    return int(os.getenv("ORDER_STEP_SECONDS", "20"))


def distance_km(a_lat, a_lon, b_lat, b_lon) -> float:
    p1, p2 = math.radians(a_lat), math.radians(b_lat)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(b_lon - a_lon) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def travel_min(user, restaurant) -> int:
    return math.ceil(distance_km(user["lat"], user["lon"], restaurant["lat"], restaurant["lon"]) / SPEED_KMPH * 60)


def is_open(r, now: datetime | None = None) -> bool:
    if not r["is_open"]:
        return False
    if os.getenv("ENFORCE_OPEN_HOURS", "false").lower() == "true" and r["opens"] and r["closes"]:
        t = (now or datetime.now(IST)).strftime("%H:%M")
        a, b = r["opens"].zfill(5), r["closes"].zfill(5)
        return a <= t < b if a <= b else t >= a or t < b  # second case crosses midnight
    return True


def user_rules(user, diet: str | None = None, exclude_allergens=None) -> tuple[str, set[str]]:
    return (stricter_diet(user["diet"], diet),
            norm_allergens(json.loads(user["allergens"])) | norm_allergens(exclude_allergens))


def problems_for(dish, diet, allergens) -> list[str]:
    return violations(diet, allergens, dish["diet_class"], bool(dish["jain"]), json.loads(dish["allergens"]))


def dish_view(d, eta: int) -> dict:
    return {"dish_id": d["id"], "name": clean_text(d["name"]), "price": d["price"], "diet": d["diet_class"],
            "jain_friendly": bool(d["jain"]), "spice_level": d["spice"], "allergens": json.loads(d["allergens"]),
            "rating": d["rating"], "eta_min": eta}


def restaurant_view(r, user) -> dict:
    return {"restaurant_id": r["id"], "name": clean_text(r["name"]), "cuisine": r["cuisine"], "rating": r["rating"],
            "distance_km": round(distance_km(user["lat"], user["lon"], r["lat"], r["lon"]), 1),
            "is_open": is_open(r)}


def search(user, query=None, cuisine=None, restaurant=None, diet=None, exclude_allergens=None, max_price=None,
           min_rating=None, max_eta_min=None, min_spice=None, max_spice=None, limit=8) -> list[dict]:
    """Open restaurants in the user's city with dishes that are safe for this user and match every filter."""
    d_diet, d_all = user_rules(user, diet, exclude_allergens)
    results = []
    for r in db.query("SELECT * FROM restaurants WHERE lower(city)=lower(?)", user["city"]):
        if not is_open(r):
            continue
        if restaurant and restaurant.lower() not in r["name"].lower():
            continue
        if min_rating is not None and r["rating"] < min_rating:
            continue
        travel = travel_min(user, r)
        matches = []
        for d in db.query("SELECT * FROM dishes WHERE restaurant_id=?", r["id"]):
            eta = d["prep_min"] + travel
            haystack = f"{d['name']} {d['cuisine']} {r['cuisine']}".lower()
            words = CATEGORIES.get((query or "").lower().strip())
            if words:
                unmatched = not any(w in d["name"].lower() for w in words)
            else:
                unmatched = bool(query) and not all(w in haystack for w in query.lower().split())
            if (problems_for(d, d_diet, d_all)
                    or (cuisine and cuisine.lower() not in f"{d['cuisine']} {r['cuisine']}".lower())
                    or unmatched
                    or (max_price is not None and d["price"] > max_price)
                    or (max_eta_min is not None and eta > max_eta_min)
                    or (min_spice is not None and d["spice"] < min_spice)
                    or (max_spice is not None and d["spice"] > max_spice)):
                continue
            matches.append(dish_view(d, eta))
        if matches:
            matches.sort(key=lambda m: (-m["rating"], m["price"]))
            results.append({**restaurant_view(r, user), "dishes": matches[:3]})
    results.sort(key=lambda x: (-x["rating"], x["dishes"][0]["eta_min"]))
    return results[: max(1, min(limit, 20))]


def menu(user, restaurant_id: str, diet=None, exclude_allergens=None) -> dict:
    r = db.one("SELECT * FROM restaurants WHERE id=?", restaurant_id)
    if not r or r["city"].lower() != user["city"].lower():
        raise CommerceError("Restaurant not found in your city.")
    d_diet, d_all = user_rules(user, diet, exclude_allergens)
    travel = travel_min(user, r)
    safe, hidden = [], 0
    for d in db.query("SELECT * FROM dishes WHERE restaurant_id=? ORDER BY name", r["id"]):
        if problems_for(d, d_diet, d_all):
            hidden += 1
        else:
            safe.append(dish_view(d, d["prep_min"] + travel))
    return {**restaurant_view(r, user), "dishes": safe, "hidden_unsafe_dishes": hidden}


def cart_rows(user):
    return db.query("SELECT d.*, c.qty FROM cart_items c JOIN dishes d ON d.id=c.dish_id "
                    "WHERE c.user_id=? ORDER BY d.id", user["id"])


def view_cart(user) -> dict:
    rows = cart_rows(user)
    if not rows:
        return {"restaurant_id": None, "restaurant_name": None, "items": [], "total": 0, "eta_min": None,
                "over_default_budget": False, "needs_extra_confirmation": False}
    r = db.one("SELECT * FROM restaurants WHERE id=?", rows[0]["restaurant_id"])
    items = [{"dish_id": x["id"], "name": clean_text(x["name"]), "qty": x["qty"], "price": x["price"],
              "line_total": x["price"] * x["qty"]} for x in rows]
    total = sum(i["line_total"] for i in items)
    return {"restaurant_id": r["id"], "restaurant_name": clean_text(r["name"]), "items": items, "total": total,
            "eta_min": max(x["prep_min"] for x in rows) + travel_min(user, r),
            "over_default_budget": total > user["budget"], "needs_extra_confirmation": total > HIGH_VALUE_LIMIT}


def add_to_cart(user, dish_id: str, quantity: int = 1, replace_cart: bool = False, diet=None,
                exclude_allergens=None, max_total: int | None = None) -> dict:
    """Set the quantity of a dish (0 removes it). A cart holds one restaurant."""
    if not 0 <= quantity <= 50:
        raise CommerceError("Quantity must be between 0 and 50.")
    d = db.one("SELECT * FROM dishes WHERE id=?", dish_id)
    if not d:
        raise CommerceError("Unknown dish_id.")
    if quantity == 0:
        with db.tx() as c:
            c.execute("DELETE FROM cart_items WHERE user_id=? AND dish_id=?", (user["id"], dish_id))
        return view_cart(user)
    r = db.one("SELECT * FROM restaurants WHERE id=?", d["restaurant_id"])
    if r["city"].lower() != user["city"].lower():
        raise CommerceError("That restaurant does not deliver to your city.")
    if not is_open(r):
        raise CommerceError("That restaurant is closed.")
    bad = problems_for(d, *user_rules(user, diet, exclude_allergens))
    if bad:
        raise CommerceError(f"Blocked: {clean_text(d['name'])} " + "; ".join(bad) + ".")
    rows = cart_rows(user)
    other = bool(rows) and rows[0]["restaurant_id"] != d["restaurant_id"]
    if other and not replace_cart:
        raise CommerceError("Cart has items from another restaurant. Pass replace_cart=true to start over.")
    keep = 0 if other else sum(x["price"] * x["qty"] for x in rows if x["id"] != dish_id)
    if max_total is not None and keep + d["price"] * quantity > max_total:
        raise CommerceError(f"Blocked: total would be ₹{keep + d['price'] * quantity}, over your limit of ₹{max_total}.")
    with db.tx() as c:
        if other:
            c.execute("DELETE FROM cart_items WHERE user_id=?", (user["id"],))
        c.execute("INSERT INTO cart_items VALUES(?,?,?) ON CONFLICT(user_id,dish_id) DO UPDATE SET qty=excluded.qty",
                  (user["id"], dish_id, quantity))
    return view_cart(user)


def _cart_hash(rows) -> str:
    return hashlib.sha256(json.dumps([[x["id"], x["qty"], x["price"]] for x in rows]).encode()).hexdigest()


def _checked_cart(user):
    """Re-validate at preview and at placement: profile, stock and opening hours can change in between."""
    rows = cart_rows(user)
    if not rows:
        raise CommerceError("Cart is empty.")
    r = db.one("SELECT * FROM restaurants WHERE id=?", rows[0]["restaurant_id"])
    if not is_open(r):
        raise CommerceError("That restaurant is closed.")
    rules = user_rules(user)
    for x in rows:
        bad = problems_for(x, *rules)
        if bad:
            raise CommerceError(f"Blocked: {clean_text(x['name'])} " + "; ".join(bad) + ".")
    return rows


def preview_order(user) -> dict:
    rows = _checked_cart(user)
    cart = view_cart(user)
    cid, expires = "cnf_" + secrets.token_urlsafe(18), time.time() + confirmation_ttl()
    with db.tx() as c:
        c.execute("DELETE FROM confirmations WHERE user_id=?", (user["id"],))
        c.execute("INSERT INTO confirmations VALUES(?,?,?,?,?,0)",
                  (cid, user["id"], _cart_hash(rows), cart["total"], expires))
    return {**cart, "confirmation_id": cid, "expires_in_seconds": confirmation_ttl(), "address": user["address"]}


def place_order(user, confirmation_id: str, confirm_high_value: bool = False) -> dict:
    with db.tx() as c:  # check and consume in one locked transaction, so an id works once
        conf = db.one("SELECT * FROM confirmations WHERE id=? AND user_id=?", confirmation_id, user["id"])
        if not conf or conf["used"]:
            raise CommerceError("Invalid confirmation id. Call preview_order first.")
        if conf["expires_at"] < time.time():
            raise CommerceError("Confirmation id expired. Call preview_order again.")
        rows = _checked_cart(user)
        if _cart_hash(rows) != conf["cart_hash"]:
            raise CommerceError("Cart changed after the preview. Call preview_order again.")
        if conf["total"] > HIGH_VALUE_LIMIT and not confirm_high_value:
            raise CommerceError(f"Order total ₹{conf['total']} is above ₹{HIGH_VALUE_LIMIT}. Ask the user again, "
                                "then retry with confirm_high_value=true.")
        cart = view_cart(user)
        oid = "ord_" + secrets.token_urlsafe(9)
        c.execute("UPDATE confirmations SET used=1 WHERE id=?", (confirmation_id,))
        c.execute("INSERT INTO orders VALUES(?,?,?,?,?,?,?,NULL)",
                  (oid, user["id"], cart["restaurant_id"], json.dumps(cart["items"]), cart["total"],
                   time.time(), cart["eta_min"]))
        c.execute("DELETE FROM cart_items WHERE user_id=?", (user["id"],))
    return track_order(user, oid)


def order_view(o) -> dict:
    # Status is derived from elapsed time, so the simulator needs no worker and survives restarts.
    if o["cancelled_at"]:
        status = "CANCELLED"
    else:
        status = STAGES[min(int((time.time() - o["placed_at"]) / max(step_seconds(), 1)), len(STAGES) - 1)]
    r = db.one("SELECT name FROM restaurants WHERE id=?", o["restaurant_id"])
    return {"order_id": o["id"], "status": status, "restaurant_name": clean_text(r["name"]),
            "items": json.loads(o["items"]), "total": o["total"], "eta_min": o["eta_min"]}


def _order(user, order_id):
    o = (db.one("SELECT * FROM orders WHERE id=? AND user_id=?", order_id, user["id"]) if order_id else
         db.one("SELECT * FROM orders WHERE user_id=? ORDER BY placed_at DESC LIMIT 1", user["id"]))
    if not o:
        raise CommerceError("Order not found.")
    return o


def track_order(user, order_id: str | None = None) -> dict:
    return order_view(_order(user, order_id))


def cancel_order(user, order_id: str | None = None) -> dict:
    o = _order(user, order_id)
    status = order_view(o)["status"]
    if status not in ("PLACED", "ACCEPTED"):
        raise CommerceError(f"Cannot cancel an order that is {status}.")
    with db.tx() as c:
        c.execute("UPDATE orders SET cancelled_at=? WHERE id=?", (time.time(), o["id"]))
    return track_order(user, o["id"])


def history(user, limit: int = 5) -> list[dict]:
    rows = db.query("SELECT * FROM orders WHERE user_id=? AND cancelled_at IS NULL ORDER BY placed_at DESC LIMIT ?",
                    user["id"], max(1, min(limit, 20)))
    return [order_view(o) for o in rows]
