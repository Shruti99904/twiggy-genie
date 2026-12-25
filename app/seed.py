"""Load restaurants and dishes from data/*.json (the organisers' dataset). Ids are kept as they are."""
import json
import os
from pathlib import Path

from . import db
from .guardrails import norm_allergens

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.getenv("DATA_DIR", ROOT / "data"))


def pick(row: dict, *names, default=None):
    for n in names:
        if n in row and row[n] not in (None, ""):
            return row[n]
    if default is None:
        raise KeyError(f"dataset row is missing {names}: {row}")
    return default


def truthy(v) -> bool:
    return v if isinstance(v, bool) else str(v).strip().lower() in ("1", "true", "yes", "y", "open")


def listing(v) -> list[str]:
    if isinstance(v, list):
        return [str(x) for x in v]
    return [x for x in str(v).replace("|", ",").replace(";", ",").split(",") if x.strip()]


def dish_class(row: dict) -> str:
    raw = str(pick(row, "diet", "veg_type", "food_type", "type", default="")).lower().replace("-", "").replace("_", "")
    if "non" in raw:
        return "nonveg"
    if "egg" in raw:
        return "egg"
    if raw in ("veg", "vegetarian", "jain", "vegan"):
        return "veg"
    for key in ("is_veg", "veg", "vegetarian"):
        if key in row:
            if truthy(row[key]):
                return "veg"
            return "egg" if str(row[key]).lower() == "egg" else "nonveg"
    raise KeyError(f"cannot tell veg from non-veg: {row}")


SPICE = {"none": 0, "mild": 1, "low": 1, "medium": 2, "hot": 3, "spicy": 3, "high": 3, "extra hot": 4}


def spice_level(v) -> int:
    return SPICE[str(v).lower()] if str(v).lower() in SPICE else int(float(v))


def load(force: bool = False) -> str:
    source = DATA
    if not force and db.one("SELECT 1 FROM restaurants LIMIT 1"):
        return str(source)
    restaurants = json.loads((source / "restaurants.json").read_text())
    dishes = json.loads((source / "dishes.json").read_text())
    with db.tx() as c:
        for r in restaurants:
            loc = r.get("location") if isinstance(r.get("location"), dict) else r
            c.execute("INSERT OR REPLACE INTO restaurants VALUES(?,?,?,?,?,?,?,?,?,?,?)", (
                str(pick(r, "id", "restaurant_id")), pick(r, "name"), pick(r, "city"),
                ", ".join(listing(pick(r, "cuisine", "cuisines"))), float(pick(r, "rating", default=0)),
                float(pick(loc, "lat", "latitude")), float(pick(loc, "lon", "lng", "longitude")),
                truthy(pick(r, "is_open", "open", default=True)),
                *(r["open_hours"].split("-") if r.get("open_hours") else (None, None)),
                r.get("description") or ""))
        for d in dishes:
            c.execute("INSERT OR REPLACE INTO dishes VALUES(?,?,?,?,?,?,?,?,?,?,?)", (
                str(pick(d, "id", "dish_id")), str(pick(d, "restaurant_id")), pick(d, "name"),
                pick(d, "cuisine", default=""), dish_class(d),
                truthy(pick(d, "jain_friendly", "is_jain", "jain", default=False)),
                spice_level(pick(d, "spice_level", "spice", default=0)),
                json.dumps(sorted(norm_allergens(listing(d.get("allergens") or [])))),
                int(round(float(pick(d, "price", "price_inr")))),
                int(pick(d, "prep_minutes", "prep_time_min", "prep_time", "prep_minutes", "prep_time_mins")),
                float(pick(d, "rating", default=0))))
    return str(source)
