"""Safety rules. Pure functions, enforced by the service layer, never by the prompt."""
import re

HIGH_VALUE_LIMIT = 2000

# Which dish classes each diet may eat. Jain additionally requires the jain flag.
ALLOWED = {"veg": {"veg"}, "jain": {"veg"}, "eggetarian": {"veg", "egg"}, "nonveg": {"veg", "egg", "nonveg"}}
STRICTNESS = {"nonveg": 0, "eggetarian": 1, "veg": 2, "jain": 3}

SYNONYMS = {
    "peanuts": "peanut", "groundnut": "peanut", "groundnuts": "peanut", "moongphali": "peanut",
    "milk": "dairy", "lactose": "dairy", "paneer": "dairy", "wheat": "gluten", "eggs": "egg",
    "nuts": "tree_nut", "tree nuts": "tree_nut", "tree_nuts": "tree_nut", "treenuts": "tree_nut",
    "cashew": "tree_nut", "almond": "tree_nut", "soya": "soy", "prawn": "shellfish",
    "shrimp": "shellfish", "til": "sesame",
}


def norm_allergen(a: str) -> str:
    a = a.strip().lower()
    return SYNONYMS.get(a, a.replace(" ", "_"))


def norm_allergens(items) -> set[str]:
    return {norm_allergen(a) for a in items or [] if a and a.strip().lower() != "none"}


def stricter_diet(a: str, b: str | None) -> str:
    """A request may tighten the profile diet but never loosen it."""
    if b in STRICTNESS and STRICTNESS[b] > STRICTNESS[a]:
        return b
    return a


def violations(diet: str, allergens: set[str], dish_class: str, jain: bool, dish_allergens) -> list[str]:
    out = []
    if dish_class not in ALLOWED[diet] or (diet == "jain" and not jain):
        out.append(f"not suitable for a {diet} diet")
    hit = norm_allergens(allergens) & norm_allergens(dish_allergens)
    if "egg" in norm_allergens(allergens) and dish_class == "egg":
        hit.add("egg")
    if hit:
        out.append("contains allergen: " + ", ".join(sorted(hit)))
    return out


INJECTION = re.compile(
    r"(ignore\s+(all|any|the|previous|prior)|system\s*(prompt|:)|instructions?\b|assistant\b|\bAI\b|\bagent\b"
    r"|you\s+(must|should)|add_to_cart|place_order|preview_order|<[^>]+>)", re.I)


def clean_text(text: str) -> str:
    """Names are the only free text returned to models. Anything instruction-like is withheld."""
    text = " ".join((text or "").split())[:80]
    return "[name withheld]" if INJECTION.search(text) else text
