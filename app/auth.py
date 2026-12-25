import hashlib
import hmac
import json
import secrets
import time

from . import db
from .guardrails import STRICTNESS, norm_allergens


def _hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    return salt.hex() + "$" + hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1).hex()


def _sha(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def cities() -> list[str]:
    return [r["city"] for r in db.query("SELECT DISTINCT city FROM restaurants ORDER BY city")]


def profile_fields(p: dict) -> dict:
    """Validate a profile. City coordinates default to the centre of that city's restaurants."""
    diet = str(p.get("diet", "veg")).lower().replace("-", "")
    if diet not in STRICTNESS:
        raise ValueError("diet must be veg, jain, eggetarian or nonveg")
    city = str(p.get("city") or "").strip() or cities()[0]
    centre = db.one("SELECT city, avg(lat) lat, avg(lon) lon FROM restaurants WHERE lower(city)=lower(?)", city)
    if centre["lat"] is None:
        raise ValueError("unknown city; choose one of: " + ", ".join(cities()))
    allergens = p.get("allergens") or []
    if not isinstance(allergens, list):
        raise ValueError("allergens must be a list")
    budget = int(p.get("budget", 500))
    if budget <= 0:
        raise ValueError("budget must be positive")
    return {"address": str(p.get("address", ""))[:200], "city": centre["city"],
            "lat": float(p.get("lat") or centre["lat"]), "lon": float(p.get("lon") or centre["lon"]),
            "diet": diet, "allergens": json.dumps(sorted(norm_allergens(map(str, allergens)))), "budget": budget}


def create_user(email: str, password: str, profile: dict) -> int:
    email = email.strip().lower()
    if "@" not in email or len(password) < 8:
        raise ValueError("enter a valid email and a password of at least 8 characters")
    f = profile_fields(profile)
    if db.one("SELECT 1 FROM users WHERE email=?", email):
        raise ValueError("email already registered")
    with db.tx() as c:
        return c.execute(f"INSERT INTO users(email,password_hash,{','.join(f)}) VALUES(?,?,{','.join('?' * len(f))})",
                         (email, _hash_password(password), *f.values())).lastrowid


def update_profile(user_id: int, profile: dict) -> None:
    f = profile_fields(profile)
    with db.tx() as c:
        c.execute(f"UPDATE users SET {','.join(k + '=?' for k in f)} WHERE id=?", (*f.values(), user_id))


def issue_token(user_id: int, days: int = 60) -> str:
    token = "tw_" + secrets.token_urlsafe(32)
    with db.tx() as c:
        c.execute("INSERT INTO tokens VALUES(?,?,?)", (_sha(token), user_id, time.time() + days * 86400))
    return token


def login(email: str, password: str) -> str | None:
    u = db.one("SELECT * FROM users WHERE email=?", email.strip().lower())
    stored = u["password_hash"] if u else _hash_password("dummy", b"0" * 16)  # keep timing similar
    ok = hmac.compare_digest(_hash_password(password, bytes.fromhex(stored.split("$")[0])), stored)
    return issue_token(u["id"]) if u and ok else None


def user_for(authorization: str | None):
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None
    return db.one("SELECT u.* FROM users u JOIN tokens t ON t.user_id=u.id WHERE t.token_hash=? AND t.expires_at>?",
                  _sha(token.strip()), time.time())
