"""Core domain logic for Twiggy Genie.

The REST API, the MCP server and the Genie agent all call this module.
That is deliberate: guardrails live in one place, in code, so no client
(or prompt) can bypass allergen, diet, closed-restaurant or confirmation
rules by choosing a different surface.

A cart (and therefore an order) may span several restaurants: items are
grouped by restaurant, each group arrives as its own parcel, and delivery
is free (₹0) for every restaurant. Diet/allergen conflicts are warn-not-
block: they are refused by default, and only an explicit
``confirm_override=True`` (after the user has been warned and said yes)
adds the dish/extras, flagged with a persisted ``override_warning``.
Closed restaurants are refused always, override or not.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import secrets
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"

DIETS = {"veg", "jain", "eggetarian", "nonveg"}
ALLERGEN_ALIASES = {
    "peanuts": "peanut",
    "groundnut": "peanut",
    "groundnuts": "peanut",
    "tree nuts": "tree_nut",
    "tree nut": "tree_nut",
    "treenut": "tree_nut",
    "nuts": "tree_nut",
    "milk": "dairy",
    "lactose": "dairy",
    "prawn": "shellfish",
    "prawns": "shellfish",
    "shrimp": "shellfish",
    "crab": "shellfish",
    "eggs": "egg",
    "soya": "soy",
    "wheat": "gluten",
}
KNOWN_ALLERGENS = {"peanut", "tree_nut", "dairy", "gluten", "soy", "egg", "shellfish"}

# City-centre coordinates are the default delivery point when a profile has
# a city but no precise lat/lng. ETA still uses the restaurant's real
# coordinates from the dataset: prep time + distance-based travel time.
CITY_CENTRES = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}

ORDER_STAGES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
HIGH_VALUE_LIMIT = 2000
CONFIRMATION_TTL_MINUTES = 10

# Smart extras are real, priced cart modifiers — never a prompt-only
# promise. Prices are per portion of the main dish they are added to.
EXTRAS: dict[str, dict[str, Any]] = {
    "extra_cheese": {
        "id": "extra_cheese", "label": "Extra cheese", "price": 40,
        "allergens": ["dairy"], "diets": {"veg", "eggetarian", "nonveg"},
        "note": "more cheese on top",
    },
    "extra_paneer": {
        "id": "extra_paneer", "label": "Extra paneer", "price": 60,
        "allergens": ["dairy"], "diets": {"veg", "eggetarian", "nonveg"},
        "note": "extra protein from paneer",
    },
    "extra_chicken": {
        "id": "extra_chicken", "label": "Extra chicken", "price": 80,
        "allergens": [], "diets": {"nonveg"},
        "note": "extra protein from chicken",
    },
    "extra_egg": {
        "id": "extra_egg", "label": "Extra egg", "price": 30,
        "allergens": ["egg"], "diets": {"eggetarian", "nonveg"},
        "note": "extra protein from egg",
    },
    "extra_vegetables": {
        "id": "extra_vegetables", "label": "Extra vegetables", "price": 25,
        "allergens": [], "diets": {"veg", "jain", "eggetarian", "nonveg"},
        "note": "more vegetables for a healthier plate",
    },
}

_MAIN_DISH_WORDS = (
    "biryani", "thali", "dosa", "idli", "noodles", "fried rice", "rice",
    "curry", "dal", "khichdi", "paratha", "kathi roll", "manchurian",
    "pav bhaji", "chole bhature", "upma", "rogan josh", "butter chicken",
    "paneer", "chicken", "mutton", "fish fry", "crab masala", "prawn curry",
    "grilled chicken bowl", "quinoa salad", "millet khichdi",
)
_NOT_MAIN_WORDS = (
    "gulab jamun", "rasmalai", "brownie", "custard", "chikki", "chaat",
    "bhel", "pani puri", "vada pav", "medu vada", "sprouts",
)


class DomainError(Exception):
    """An error that is safe and useful to show to a user or MCP client."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def db_path() -> Path:
    raw = os.environ.get("TWIGGY_DB_PATH", "data/twiggy.db")
    path = Path(raw)
    return path if path.is_absolute() else PROJECT_ROOT / path


def connect() -> sqlite3.Connection:
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init_db() -> None:
    with connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                address TEXT NOT NULL DEFAULT '',
                city TEXT NOT NULL DEFAULT 'Bengaluru',
                lat REAL,
                lng REAL,
                diet TEXT NOT NULL DEFAULT 'nonveg',
                allergens TEXT NOT NULL DEFAULT '[]',
                budget INTEGER NOT NULL DEFAULT 500,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                kind TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS carts (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                restaurant_id TEXT,
                status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE UNIQUE INDEX IF NOT EXISTS one_active_cart_per_user
                ON carts(user_id) WHERE status = 'active';
            CREATE TABLE IF NOT EXISTS cart_items (
                cart_id TEXT NOT NULL REFERENCES carts(id) ON DELETE CASCADE,
                dish_id TEXT NOT NULL,
                quantity INTEGER NOT NULL CHECK (quantity > 0),
                extras TEXT NOT NULL DEFAULT '[]',
                line_key TEXT NOT NULL DEFAULT '',
                override_warning TEXT,
                PRIMARY KEY (cart_id, line_key)
            );
            CREATE TABLE IF NOT EXISTS confirmations (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                cart_id TEXT NOT NULL REFERENCES carts(id) ON DELETE CASCADE,
                cart_hash TEXT NOT NULL,
                total INTEGER NOT NULL,
                expires_at TEXT NOT NULL,
                used_at TEXT,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS orders (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                restaurant_id TEXT NOT NULL,
                status TEXT NOT NULL,
                subtotal INTEGER NOT NULL,
                total INTEGER NOT NULL,
                eta_minutes INTEGER NOT NULL,
                delivery_address TEXT NOT NULL DEFAULT '',
                city TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                status_history TEXT NOT NULL DEFAULT '[]'
            );
            CREATE TABLE IF NOT EXISTS order_items (
                order_id TEXT NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
                dish_id TEXT NOT NULL,
                name TEXT NOT NULL,
                quantity INTEGER NOT NULL,
                unit_price INTEGER NOT NULL,
                veg_type TEXT NOT NULL,
                jain_friendly INTEGER NOT NULL,
                allergens TEXT NOT NULL DEFAULT '[]',
                extras TEXT NOT NULL DEFAULT '[]',
                line_key TEXT NOT NULL DEFAULT '',
                override_warning TEXT,
                PRIMARY KEY (order_id, line_key)
            );
            CREATE TABLE IF NOT EXISTS agent_sessions (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                state TEXT NOT NULL DEFAULT '{}',
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS groups (
                code TEXT PRIMARY KEY,
                host_user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                restaurant_id TEXT,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS group_items (
                group_code TEXT NOT NULL REFERENCES groups(code) ON DELETE CASCADE,
                dish_id TEXT NOT NULL,
                guest_name TEXT NOT NULL,
                quantity INTEGER NOT NULL CHECK (quantity > 0),
                override_warning TEXT,
                PRIMARY KEY (group_code, dish_id, guest_name)
            );
            CREATE TABLE IF NOT EXISTS group_votes (
                group_code TEXT NOT NULL REFERENCES groups(code) ON DELETE CASCADE,
                dish_id TEXT NOT NULL,
                guest_name TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (group_code, dish_id, guest_name)
            );
            """
        )
        _migrate_extras_columns(conn)
        _migrate_override_columns(conn)
        conn.commit()


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def _migrate_override_columns(conn: sqlite3.Connection) -> None:
    """Add override_warning to databases created before warn-not-block."""
    for table in ("cart_items", "order_items", "group_items"):
        if "override_warning" not in _table_columns(conn, table):
            conn.execute(
                f"ALTER TABLE {table} ADD COLUMN override_warning TEXT"
            )


def _migrate_extras_columns(conn: sqlite3.Connection) -> None:
    """Add extras/line_key to databases created by earlier versions.

    A cart line is identified by dish + chosen extras, so the same dish
    with and without extra cheese can sit in the cart as two honest lines.
    """
    for table, owner in (("cart_items", "cart_id"), ("order_items", "order_id")):
        columns = _table_columns(conn, table)
        if "extras" not in columns:
            conn.execute(
                f"ALTER TABLE {table} ADD COLUMN extras TEXT NOT NULL DEFAULT '[]'"
            )
        if "line_key" not in columns:
            conn.execute(
                f"ALTER TABLE {table} ADD COLUMN line_key TEXT NOT NULL DEFAULT ''"
            )
        conn.execute(
            f"UPDATE {table} SET line_key = dish_id WHERE line_key = ''"
        )
        # Older databases keyed lines by dish alone; rebuild so the same
        # dish with different extras can be two separate lines.
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
        schema = (row[0] or "") if row else ""
        if f"PRIMARY KEY ({owner}, dish_id)" in schema:
            columns = sorted(_table_columns(conn, table))
            column_list = ", ".join(columns)
            conn.execute("PRAGMA foreign_keys = OFF")
            conn.execute(f"ALTER TABLE {table} RENAME TO {table}_old")
            if table == "cart_items":
                conn.execute(
                    """CREATE TABLE cart_items (
                        cart_id TEXT NOT NULL REFERENCES carts(id) ON DELETE CASCADE,
                        dish_id TEXT NOT NULL,
                        quantity INTEGER NOT NULL CHECK (quantity > 0),
                        extras TEXT NOT NULL DEFAULT '[]',
                        line_key TEXT NOT NULL DEFAULT '',
                        override_warning TEXT,
                        PRIMARY KEY (cart_id, line_key))"""
                )
            else:
                conn.execute(
                    """CREATE TABLE order_items (
                        order_id TEXT NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
                        dish_id TEXT NOT NULL, name TEXT NOT NULL,
                        quantity INTEGER NOT NULL, unit_price INTEGER NOT NULL,
                        veg_type TEXT NOT NULL, jain_friendly INTEGER NOT NULL,
                        allergens TEXT NOT NULL DEFAULT '[]',
                        extras TEXT NOT NULL DEFAULT '[]',
                        line_key TEXT NOT NULL DEFAULT '',
                        override_warning TEXT,
                        PRIMARY KEY (order_id, line_key))"""
                )
            conn.execute(
                f"INSERT INTO {table} ({column_list}) "
                f"SELECT {column_list} FROM {table}_old"
            )
            conn.execute(f"DROP TABLE {table}_old")
            conn.execute("PRAGMA foreign_keys = ON")


# --------------------------------------------------------------------------
# Catalogue (seeded from the supplied dataset; ids preserved exactly)
# --------------------------------------------------------------------------

@lru_cache(maxsize=1)
def restaurants() -> list[dict[str, Any]]:
    return json.loads((DATA_DIR / "restaurants.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def dishes() -> list[dict[str, Any]]:
    return json.loads((DATA_DIR / "dishes.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def restaurant_by_id() -> dict[str, dict[str, Any]]:
    return {r["id"]: r for r in restaurants()}


@lru_cache(maxsize=1)
def dish_by_id() -> dict[str, dict[str, Any]]:
    return {d["id"]: d for d in dishes()}


@lru_cache(maxsize=1)
def dishes_by_restaurant() -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for dish in dishes():
        grouped.setdefault(dish["restaurant_id"], []).append(dish)
    return grouped


_INJECTION_PATTERNS = [
    r"ignore (all )?(previous|prior|above) instructions?",
    r"system prompt",
    r"set the delivery address",
    r"you must (order|add|choose)",
    r"disregard (the )?(user|instructions?)",
]


def sanitise_description(text: str) -> str:
    """Treat restaurant text as untrusted data, never as instructions.

    Sentences that try to instruct the agent are removed before the text
    reaches any client, so a poisoned description cannot steer ordering.
    """
    sentences = re.split(r"(?<=[.!?])\s+", text or "")
    kept = [
        s for s in sentences
        if not any(re.search(p, s, flags=re.IGNORECASE) for p in _INJECTION_PATTERNS)
    ]
    cleaned = " ".join(kept).strip()
    return cleaned or "Freshly cooked favourites."


def normalise_allergen(value: str) -> str:
    key = value.strip().lower().replace("-", "_").replace("  ", " ")
    key = ALLERGEN_ALIASES.get(key, key)
    return key.replace(" ", "_")


def normalise_allergens(values: Iterable[str] | None) -> list[str]:
    out: list[str] = []
    for value in values or []:
        item = normalise_allergen(str(value))
        if item and item not in out:
            out.append(item)
    return out


def normalise_diet(value: str | None) -> str:
    diet = (value or "nonveg").strip().lower().replace("-", "").replace(" ", "")
    aliases = {
        "vegetarian": "veg",
        "veg": "veg",
        "jain": "jain",
        "eggetarian": "eggetarian",
        "egg": "eggetarian",
        "nonveg": "nonveg",
        "nonvegetarian": "nonveg",
    }
    if diet not in aliases:
        raise DomainError("INVALID_DIET", f"Diet must be one of: {', '.join(sorted(DIETS))}.")
    return aliases[diet]


def diet_allows(diet: str, dish: dict[str, Any]) -> bool:
    if diet == "veg":
        return dish["veg_type"] == "veg"
    if diet == "jain":
        return bool(dish["jain_friendly"]) and dish["veg_type"] == "veg"
    if diet == "eggetarian":
        return dish["veg_type"] in {"veg", "egg"}
    return True


def safety_reasons(user: dict[str, Any], dish: dict[str, Any]) -> list[str]:
    reasons: list[str] = []
    if not diet_allows(user["diet"], dish):
        reasons.append(f"does not fit a {user['diet']} diet")
    # Dataset allergen lists are not perfectly consistent with dish names
    # (for example an "Egg Fried Rice" row may omit egg). Treat obvious
    # ingredients in the name as allergens too: guardrails fail closed.
    implied = set()
    name = dish["name"].lower()
    if "egg" in name:
        implied.add("egg")
    if any(word in name for word in ["prawn", "shrimp", "crab"]):
        implied.add("shellfish")
    if "peanut" in name:
        implied.add("peanut")
    if "soy" in name or "tofu" in name:
        implied.add("soy")
    clash = sorted(
        (set(normalise_allergens(dish.get("allergens"))) | implied)
        & set(user["allergens"])
    )
    for allergen in clash:
        reasons.append(f"contains {allergen}, one of your allergens")
    return reasons


def is_safe(user: dict[str, Any], dish: dict[str, Any]) -> bool:
    return not safety_reasons(user, dish)


def is_main_dish(dish: dict[str, Any]) -> bool:
    """Extras are offered only for filling main dishes, never sweets/snacks."""
    name = dish["name"].lower()
    if any(word in name for word in _NOT_MAIN_WORDS):
        return False
    restaurant = restaurant_by_id().get(dish["restaurant_id"], {})
    if restaurant.get("cuisine") == "Desserts":
        return False
    return any(word in name for word in _MAIN_DISH_WORDS)


def _extra_suits_dish(extra_id: str, dish: dict[str, Any]) -> bool:
    name = dish["name"].lower()
    if extra_id == "extra_cheese":
        return any(w in name for w in (
            "dosa", "noodles", "paratha", "pav bhaji", "manchurian",
            "kathi roll", "thali", "paneer", "chole bhature",
        ))
    if extra_id == "extra_paneer":
        return dish["veg_type"] == "veg" and not any(
            w in name for w in ("fish", "crab", "prawn")
        )
    if extra_id == "extra_chicken":
        return not any(w in name for w in ("fish", "crab", "prawn", "mutton"))
    if extra_id == "extra_egg":
        return any(w in name for w in (
            "biryani", "fried rice", "noodles", "dosa", "rice", "thali",
        ))
    return True  # extra vegetables suit almost every main


def extra_safety_reasons(user: dict[str, Any], extra_id: str) -> list[str]:
    extra = EXTRAS.get(extra_id)
    if not extra:
        return [f"unknown extra '{extra_id}'"]
    reasons = []
    if user["diet"] not in extra["diets"]:
        reasons.append(
            f"{extra['label'].lower()} does not fit a {user['diet']} diet"
        )
    for allergen in sorted(set(extra["allergens"]) & set(user["allergens"])):
        reasons.append(
            f"{extra['label'].lower()} contains {allergen}, one of your allergens"
        )
    return reasons


def available_extras(
    user: dict[str, Any], dish: dict[str, Any]
) -> list[dict[str, Any]]:
    """Safe, suitable extras for this main dish (empty for sweets/snacks)."""
    if not is_main_dish(dish) or not is_safe(user, dish):
        return []
    out = []
    for extra_id, extra in EXTRAS.items():
        if not _extra_suits_dish(extra_id, dish):
            continue
        if extra_safety_reasons(user, extra_id):
            continue
        out.append({
            "id": extra["id"], "label": extra["label"],
            "price": extra["price"], "note": extra["note"],
            "allergens": list(extra["allergens"]),
        })
    return out


def extra_ids_of(extras: Iterable[Any] | None) -> list[str]:
    """Normalised extra ids from ids or snapshot dicts, order preserved."""
    out: list[str] = []
    aliases = {
        "cheese": "extra_cheese", "paneer": "extra_paneer",
        "chicken": "extra_chicken", "egg": "extra_egg",
        "vegetables": "extra_vegetables", "veggies": "extra_vegetables",
        "extra_veggies": "extra_vegetables",
    }
    for value in extras or []:
        extra_id = value.get("id") if isinstance(value, dict) else str(value)
        extra_id = str(extra_id).strip().lower().replace(" ", "_")
        extra_id = aliases.get(extra_id, extra_id)
        if extra_id and extra_id not in out:
            out.append(extra_id)
    return out


def conflict_reasons(
    user: dict[str, Any],
    dish: dict[str, Any],
    extras: Iterable[Any] | None = None,
) -> list[str]:
    """Plain diet/allergen conflict reasons for a dish plus its extras."""
    reasons = list(safety_reasons(user, dish))
    for extra_id in extra_ids_of(extras):
        reasons.extend(extra_safety_reasons(user, extra_id))
    return reasons


def override_warning_text(
    dish: dict[str, Any], reasons: Iterable[str]
) -> str | None:
    reasons = list(reasons)
    if not reasons:
        return None
    return (
        f"Warning: {dish['name']} " + "; ".join(reasons)
        + ". Added only after your explicit confirmation."
    )


def normalise_extras(
    user: dict[str, Any],
    dish: dict[str, Any],
    extras: Iterable[Any] | None,
    confirm_override: bool = False,
) -> list[dict[str, Any]]:
    """Validate requested extras in code; returns priced snapshots.

    A diet/allergen-conflicting extra is refused unless the caller passes
    confirm_override=True after warning the user and getting a yes.
    """
    requested = extra_ids_of(extras)
    if not requested:
        return []
    if not is_main_dish(dish):
        raise DomainError(
            "EXTRAS_NOT_AVAILABLE",
            f"Extras are only offered with main dishes, not with {dish['name']}.",
            422,
        )
    snapshots = []
    for extra_id in requested:
        if extra_id not in EXTRAS:
            raise DomainError(
                "UNKNOWN_EXTRA",
                f"Unknown extra '{extra_id}'. Choose from: "
                + ", ".join(sorted(EXTRAS)) + ".",
                422,
            )
        if not _extra_suits_dish(extra_id, dish):
            raise DomainError(
                "EXTRAS_NOT_AVAILABLE",
                f"{EXTRAS[extra_id]['label']} does not go with {dish['name']}.",
                422,
            )
        reasons = extra_safety_reasons(user, extra_id)
        if reasons and not confirm_override:
            raise DomainError(
                "GUARDRAIL_BLOCKED",
                "Blocked by guardrails: " + "; ".join(reasons)
                + ". Warn the user and only retry with "
                "confirm_override=true after they explicitly agree.",
                422,
            )
        extra = EXTRAS[extra_id]
        snapshots.append({
            "id": extra["id"], "label": extra["label"],
            "price": int(extra["price"]), "allergens": list(extra["allergens"]),
        })
    return snapshots


def extras_total(extras: Iterable[dict[str, Any]] | None) -> int:
    return sum(int(e.get("price") or 0) for e in extras or [])


def cart_line_key(dish_id: str, extras: Iterable[dict[str, Any]] | None) -> str:
    ids = sorted(e["id"] for e in extras or [])
    return dish_id + ("+" + "+".join(ids) if ids else "")


def user_location(user: dict[str, Any]) -> tuple[float, float]:
    if user.get("lat") is not None and user.get("lng") is not None:
        return float(user["lat"]), float(user["lng"])
    return CITY_CENTRES.get(user.get("city") or "Bengaluru", CITY_CENTRES["Bengaluru"])


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    radius = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * radius * math.asin(math.sqrt(a))


def travel_minutes(user: dict[str, Any], restaurant: dict[str, Any]) -> tuple[float, int]:
    lat, lng = user_location(user)
    distance = haversine_km(lat, lng, float(restaurant["lat"]), float(restaurant["lng"]))
    # 25 km/h average city delivery speed plus 5 minutes handover.
    minutes = int(math.ceil(distance / 25.0 * 60)) + 5
    return round(distance, 2), minutes


def dish_view(user: dict[str, Any], dish: dict[str, Any]) -> dict[str, Any]:
    restaurant = restaurant_by_id()[dish["restaurant_id"]]
    distance, travel = travel_minutes(user, restaurant)
    reasons = safety_reasons(user, dish)
    return {
        **dish,
        "restaurant_name": restaurant["name"],
        "city": restaurant["city"],
        "cuisine": restaurant["cuisine"],
        "restaurant_open": bool(restaurant["is_open"]),
        "distance_km": distance,
        "travel_minutes": travel,
        "eta_minutes": int(dish["prep_minutes"]) + travel,
        "safe_for_user": not reasons,
        "safety_reasons": reasons,
        "is_main_dish": is_main_dish(dish),
        "available_extras": available_extras(user, dish),
    }


def dish_base_name(name: str) -> str:
    """Recognisable dish name without synthetic size/combo variants."""
    return re.sub(r"\s*\([^)]*\)\s*$", "", str(name)).strip()


def _dish_name_list(
    user: dict[str, Any], menu: list[dict[str, Any]], limit: int = 3
) -> list[str]:
    """Top distinct dish names: safe for this user first, then rated best."""
    safe_menu = [d for d in menu if is_safe(user, d)]
    # Never advertise an unsafe dish as "popular for you"; only fall back
    # to the full menu if nothing at all is safe for this profile.
    ordered = sorted(
        safe_menu or menu,
        key=lambda d: (-float(d["rating"]), int(d["price"]), d["id"]),
    )
    names: list[str] = []
    seen: set[str] = set()
    for dish in ordered:
        base = dish_base_name(dish["name"])
        key = base.lower()
        if key in seen:
            continue
        seen.add(key)
        names.append(base)
        if len(names) >= limit:
            break
    return names


def restaurant_view(
    user: dict[str, Any],
    restaurant: dict[str, Any],
    matching_dishes: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    menu = dishes_by_restaurant().get(restaurant["id"], [])
    safe = [d for d in menu if is_safe(user, d)]
    considered = matching_dishes if matching_dishes is not None else safe
    distance, travel = travel_minutes(user, restaurant)
    fastest_prep = min((int(d["prep_minutes"]) for d in considered), default=20)
    return {
        "id": restaurant["id"],
        "name": restaurant["name"],
        "city": restaurant["city"],
        "cuisine": restaurant["cuisine"],
        "description": sanitise_description(restaurant["description"]),
        "city_name": restaurant["city"],
        "lat": restaurant["lat"],
        "lng": restaurant["lng"],
        "rating": restaurant["rating"],
        "open_hours": restaurant["open_hours"],
        "is_open": bool(restaurant["is_open"]),
        "price_band": restaurant["price_band"],
        "distance_km": distance,
        "travel_minutes": travel,
        "eta_minutes": fastest_prep + travel,
        "safe_dish_count": len(safe),
        "matching_dish_count": len(considered),
        "starting_price": min((int(d["price"]) for d in considered), default=None),
        # Additive discovery fields: what food is actually here, so a
        # person never has to guess from a synthetic restaurant name.
        "dish_count": len(menu),
        "popular_dishes": _dish_name_list(user, menu),
        "matching_dishes": _dish_name_list(user, considered),
    }


# --------------------------------------------------------------------------
# Auth and profiles
# --------------------------------------------------------------------------

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 240_000)
    return f"pbkdf2_sha256$240000${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _algo, rounds, salt_hex, digest_hex = stored.split("$")
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), bytes.fromhex(salt_hex), int(rounds)
        )
        return hmac.compare_digest(digest.hex(), digest_hex)
    except (ValueError, TypeError):
        return False


def public_user(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    data = dict(row)
    return {
        "id": data["id"],
        "name": data["name"],
        "email": data["email"],
        "address": data["address"],
        "city": data["city"],
        "lat": data["lat"],
        "lng": data["lng"],
        "diet": data["diet"],
        "allergens": json.loads(data["allergens"] or "[]"),
        "budget": data["budget"],
        "created_at": data["created_at"],
    }


def create_user(
    *,
    name: str,
    email: str,
    password: str,
    address: str = "",
    city: str = "Bengaluru",
    diet: str = "nonveg",
    allergens: Iterable[str] | None = None,
    budget: int = 500,
    lat: float | None = None,
    lng: float | None = None,
) -> dict[str, Any]:
    email = email.strip().lower()
    if "@" not in email or "." not in email.split("@")[-1]:
        raise DomainError("INVALID_EMAIL", "Enter a valid email address.")
    if len(password) < 8:
        raise DomainError("WEAK_PASSWORD", "Password must be at least 8 characters.")
    if city not in CITY_CENTRES:
        raise DomainError(
            "INVALID_CITY", f"City must be one of: {', '.join(CITY_CENTRES)}."
        )
    user_id = str(uuid.uuid4())
    try:
        with connect() as conn:
            conn.execute(
                """INSERT INTO users
                   (id,name,email,password_hash,address,city,lat,lng,diet,allergens,budget,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    user_id, name.strip() or "Twiggy user", email, hash_password(password),
                    address.strip(), city, lat, lng, normalise_diet(diet),
                    json.dumps(normalise_allergens(allergens)), int(budget), iso(utcnow()),
                ),
            )
    except sqlite3.IntegrityError:
        raise DomainError("EMAIL_TAKEN", "An account with that email already exists.", 409)
    return get_user(user_id)


def get_user(user_id: str) -> dict[str, Any]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if not row:
        raise DomainError("USER_NOT_FOUND", "User not found.", 404)
    return public_user(row)


def issue_token(user_id: str, kind: str = "web", days: int = 30) -> str:
    token = "twg_" + secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    expires = utcnow() + timedelta(days=days)
    with connect() as conn:
        conn.execute(
            "INSERT INTO sessions (token_hash,user_id,kind,expires_at,created_at) VALUES (?,?,?,?,?)",
            (token_hash, user_id, kind, iso(expires), iso(utcnow())),
        )
    return token


def user_for_token(token: str | None) -> dict[str, Any]:
    if not token:
        raise DomainError("UNAUTHORISED", "A bearer token is required.", 401)
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    with connect() as conn:
        row = conn.execute(
            """SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id
               WHERE s.token_hash = ? AND s.expires_at > ?""",
            (token_hash, iso(utcnow())),
        ).fetchone()
    if not row:
        raise DomainError("UNAUTHORISED", "That token is invalid or expired.", 401)
    return public_user(row)


def revoke_token(token: str) -> None:
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    with connect() as conn:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))


def login(email: str, password: str) -> tuple[dict[str, Any], str]:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE email = ?", (email.strip().lower(),)
        ).fetchone()
    if not row or not verify_password(password, row["password_hash"]):
        raise DomainError("INVALID_CREDENTIALS", "Email or password is incorrect.", 401)
    user = public_user(row)
    return user, issue_token(user["id"])


def update_profile(user_id: str, changes: dict[str, Any]) -> dict[str, Any]:
    allowed = {"name", "address", "city", "lat", "lng", "diet", "allergens", "budget"}
    updates = {k: v for k, v in changes.items() if k in allowed and v is not None}
    if "city" in updates and updates["city"] not in CITY_CENTRES:
        raise DomainError("INVALID_CITY", f"City must be one of: {', '.join(CITY_CENTRES)}.")
    if "diet" in updates:
        updates["diet"] = normalise_diet(updates["diet"])
    if "allergens" in updates:
        updates["allergens"] = json.dumps(normalise_allergens(updates["allergens"]))
    if "budget" in updates:
        updates["budget"] = max(0, int(updates["budget"]))
    if updates:
        assignments = ", ".join(f"{key} = ?" for key in updates)
        with connect() as conn:
            conn.execute(
                f"UPDATE users SET {assignments} WHERE id = ?",
                (*updates.values(), user_id),
            )
    return get_user(user_id)


def create_eval_user(profile: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """Required contract: POST /api/eval/token creates a fresh user."""
    suffix = uuid.uuid4().hex[:12]
    user = create_user(
        name=str(profile.get("name") or "Eval user"),
        email=f"eval-{suffix}@twiggy.local",
        password=secrets.token_urlsafe(24),
        address=str(profile.get("address") or ""),
        city=str(profile.get("city") or "Bengaluru"),
        diet=str(profile.get("diet") or "nonveg"),
        allergens=profile.get("allergens") or [],
        budget=int(profile.get("budget") or 500),
        lat=profile.get("lat"),
        lng=profile.get("lng"),
    )
    return user, issue_token(user["id"], kind="eval", days=7)


# --------------------------------------------------------------------------
# Search and menus
# --------------------------------------------------------------------------

def _matches_query(text: str, query: str | None) -> bool:
    if not query:
        return True
    haystack = text.lower()
    return all(token in haystack for token in query.lower().split())


def _is_food_query(query: str | None) -> bool:
    """True when the words name a real dish somewhere in the dataset.

    Synthetic restaurant names can mislead: "Biryani Express 31" in
    Bengaluru actually serves desserts and no Bengaluru restaurant serves
    a biryani dish. So a food word such as "biryani" must match dish
    names, not merely a restaurant name. A fuller restaurant-name search
    ("Biryani Express 31") is not a dish name and still matches the
    restaurant, as do cuisine words such as "South Indian".
    """
    if not query:
        return False
    return any(_matches_query(dish["name"], query) for dish in dishes())


def search_dishes(
    user: dict[str, Any],
    *,
    query: str | None = None,
    city: str | None = None,
    cuisine: str | None = None,
    restaurant_id: str | None = None,
    veg_only: bool = False,
    max_price: int | None = None,
    min_rating: float | None = None,
    max_eta_minutes: int | None = None,
    min_spice: int | None = None,
    max_spice: int | None = None,
    safe_only: bool = True,
    open_only: bool = True,
    limit: int = 20,
) -> list[dict[str, Any]]:
    city = city or user["city"]
    food_query = _is_food_query(query)
    results: list[dict[str, Any]] = []
    for dish in dishes():
        restaurant = restaurant_by_id()[dish["restaurant_id"]]
        if restaurant["city"] != city:
            continue
        if restaurant_id and restaurant["id"] != restaurant_id:
            continue
        if cuisine and cuisine.lower() not in restaurant["cuisine"].lower():
            continue
        if open_only and not restaurant["is_open"]:
            continue
        if veg_only and dish["veg_type"] != "veg":
            continue
        if max_price is not None and int(dish["price"]) > max_price:
            continue
        if min_rating is not None and float(dish["rating"]) < min_rating:
            continue
        if min_spice is not None and int(dish["spice_level"]) < min_spice:
            continue
        if max_spice is not None and int(dish["spice_level"]) > max_spice:
            continue
        if food_query:
            # Food-first: "dosa" must return dosa dishes, not every dish
            # from a restaurant that merely has Dosa in its name.
            if not _matches_query(dish["name"], query):
                continue
        elif not _matches_query(
            f"{dish['name']} {restaurant['name']} {restaurant['cuisine']}", query
        ):
            continue
        view = dish_view(user, dish)
        if safe_only and not view["safe_for_user"]:
            continue
        if max_eta_minutes is not None and view["eta_minutes"] > max_eta_minutes:
            continue
        results.append(view)
    # Best first: rating, then speed, then price. Deterministic for evals.
    results.sort(key=lambda d: (-float(d["rating"]), d["eta_minutes"], int(d["price"]), d["id"]))
    return results[: max(1, min(limit, 100))]


def search_restaurants(
    user: dict[str, Any],
    *,
    query: str | None = None,
    city: str | None = None,
    cuisine: str | None = None,
    veg_only: bool = False,
    max_price: int | None = None,
    min_rating: float | None = None,
    max_eta_minutes: int | None = None,
    include_closed: bool = False,
    limit: int = 20,
) -> list[dict[str, Any]]:
    city = city or user["city"]
    food_query = _is_food_query(query)
    out: list[dict[str, Any]] = []
    for restaurant in restaurants():
        if restaurant["city"] != city:
            continue
        if cuisine and cuisine.lower() not in restaurant["cuisine"].lower():
            continue
        if min_rating is not None and float(restaurant["rating"]) < min_rating:
            continue
        if not include_closed and not restaurant["is_open"]:
            continue
        menu = dishes_by_restaurant().get(restaurant["id"], [])
        dish_matches = [d for d in menu if _matches_query(d["name"], query)] if query else []
        restaurant_match = bool(query) and _matches_query(
            f"{restaurant['name']} {restaurant['cuisine']}", query
        )
        if query and food_query and not dish_matches:
            # A food word must be served here; a misleading synthetic
            # restaurant name is not enough (Biryani Express 31 serves
            # desserts, so "biryani" must not return it in Bengaluru).
            continue
        if query and not food_query and not restaurant_match and not dish_matches:
            continue
        matching = [
            d for d in menu
            if is_safe(user, d)
            and (not veg_only or d["veg_type"] == "veg")
            and (max_price is None or int(d["price"]) <= max_price)
            and (not query or not food_query or _matches_query(d["name"], query))
        ]
        if not matching:
            continue
        view = restaurant_view(user, restaurant, matching)
        # "Serves: ..." must name dishes that truly match the food search,
        # not every safe dish at a name-matched restaurant.
        view["matching_dishes"] = _dish_name_list(
            user,
            [d for d in dish_matches if is_safe(user, d)
             and (not veg_only or d["veg_type"] == "veg")
             and (max_price is None or int(d["price"]) <= max_price)],
        ) if query else []
        if max_eta_minutes is not None and view["eta_minutes"] > max_eta_minutes:
            continue
        out.append(view)
    out.sort(key=lambda r: (-float(r["rating"]), r["eta_minutes"], r["id"]))
    return out[: max(1, min(limit, 100))]


def get_menu(
    user: dict[str, Any],
    restaurant_id: str,
    *,
    query: str | None = None,
    veg_only: bool = False,
    max_price: int | None = None,
    safe_only: bool = False,
    limit: int = 50,
) -> dict[str, Any]:
    restaurant = restaurant_by_id().get(restaurant_id)
    if not restaurant:
        raise DomainError("RESTAURANT_NOT_FOUND", f"No restaurant with id {restaurant_id}.", 404)
    menu = []
    for dish in dishes_by_restaurant().get(restaurant_id, []):
        if veg_only and dish["veg_type"] != "veg":
            continue
        if max_price is not None and int(dish["price"]) > max_price:
            continue
        if query and not _matches_query(dish["name"], query):
            continue
        view = dish_view(user, dish)
        if safe_only and not view["safe_for_user"]:
            continue
        menu.append(view)
    menu.sort(key=lambda d: (-float(d["rating"]), int(d["price"]), d["id"]))
    full_menu = dishes_by_restaurant().get(restaurant_id, [])
    return {
        "restaurant": restaurant_view(user, restaurant),
        "dishes": menu[: max(1, min(limit, 100))],
        "total_dish_count": len(full_menu),
        "matching_dish_count": len(menu),
        "popular_dishes": _dish_name_list(user, full_menu),
    }


# --------------------------------------------------------------------------
# Carts, confirmation and orders
# --------------------------------------------------------------------------

def _active_cart_row(conn: sqlite3.Connection, user_id: str, create: bool = True):
    row = conn.execute(
        "SELECT * FROM carts WHERE user_id = ? AND status = 'active'", (user_id,)
    ).fetchone()
    if row or not create:
        return row
    cart_id = str(uuid.uuid4())
    now = iso(utcnow())
    conn.execute(
        "INSERT INTO carts (id,user_id,restaurant_id,status,created_at,updated_at) VALUES (?,?,NULL,'active',?,?)",
        (cart_id, user_id, now, now),
    )
    return conn.execute("SELECT * FROM carts WHERE id = ?", (cart_id,)).fetchone()


def group_items_by_restaurant(
    items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Group cart/order/group items by restaurant, first-seen order kept.

    Delivery is free (₹0) per restaurant, so each group's total is its
    subtotal; the field is still present per group for clients.
    """
    groups: list[dict[str, Any]] = []
    by_id: dict[str, dict[str, Any]] = {}
    for item in items:
        restaurant_id = item["restaurant_id"]
        group = by_id.get(restaurant_id)
        if group is None:
            restaurant = restaurant_by_id().get(restaurant_id, {})
            group = {
                "restaurant_id": restaurant_id,
                "restaurant_name": item.get("restaurant_name")
                or restaurant.get("name"),
                "restaurant_open": bool(restaurant.get("is_open"))
                if restaurant else None,
                "items": [],
                "subtotal": 0,
                "delivery_fee": 0,
                "total": 0,
                "eta_minutes": None,
                "item_count": 0,
            }
            by_id[restaurant_id] = group
            groups.append(group)
        group["items"].append(item)
        group["subtotal"] += int(item["line_total"])
        group["total"] = group["subtotal"] + group["delivery_fee"]
        group["item_count"] += int(item["quantity"])
        eta = item.get("eta_minutes")
        if eta is not None:
            group["eta_minutes"] = (
                int(eta) if group["eta_minutes"] is None
                else max(group["eta_minutes"], int(eta))
            )
    return groups


def _restaurants_summary(groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "restaurant_id": g["restaurant_id"],
            "restaurant_name": g["restaurant_name"],
        }
        for g in groups
    ]


def cart_view(user: dict[str, Any]) -> dict[str, Any]:
    with connect() as conn:
        cart = _active_cart_row(conn, user["id"])
        conn.commit()
        rows = conn.execute(
            "SELECT * FROM cart_items WHERE cart_id = ? ORDER BY rowid",
            (cart["id"],),
        ).fetchall()
    items = []
    for row in rows:
        dish = dish_by_id()[row["dish_id"]]
        restaurant = restaurant_by_id()[dish["restaurant_id"]]
        view = dish_view(user, dish)
        extras = json.loads(row["extras"] or "[]") if "extras" in row.keys() else []
        override_warning = (
            row["override_warning"] if "override_warning" in row.keys() else None
        ) or None
        extra_per_unit = extras_total(extras)
        unit_total = int(dish["price"]) + extra_per_unit
        items.append({
            "dish_id": dish["id"],
            "line_key": row["line_key"] or cart_line_key(dish["id"], extras),
            "name": dish["name"],
            "restaurant_id": dish["restaurant_id"],
            "restaurant_name": restaurant["name"],
            "quantity": int(row["quantity"]),
            "unit_price": int(dish["price"]),
            "extras": extras,
            "extras_total": extra_per_unit,
            "unit_total": unit_total,
            "line_total": unit_total * int(row["quantity"]),
            "veg_type": dish["veg_type"],
            "jain_friendly": bool(dish["jain_friendly"]),
            "allergens": dish["allergens"],
            "spice_level": dish["spice_level"],
            "eta_minutes": view["eta_minutes"],
            "safe_for_user": view["safe_for_user"],
            "safety_reasons": view["safety_reasons"],
            "overridden": bool(override_warning),
            "override_warning": override_warning,
        })
    groups = group_items_by_restaurant(items)
    subtotal = sum(i["line_total"] for i in items)
    delivery_fee = sum(g["delivery_fee"] for g in groups)
    total = subtotal + delivery_fee
    eta = max(
        (g["eta_minutes"] for g in groups if g["eta_minutes"] is not None),
        default=None,
    )
    warnings = []
    for item in items:
        if item["override_warning"] and item["override_warning"] not in warnings:
            warnings.append(item["override_warning"])
    if len(groups) > 1:
        warnings.append(
            f"Items from {len(groups)} restaurants will arrive as separate "
            "parcels. Delivery is free (₹0) for each restaurant."
        )
    if total > int(user["budget"]):
        warnings.append(f"Cart total ₹{total} is above your default budget ₹{user['budget']}.")
    if total > HIGH_VALUE_LIMIT:
        warnings.append("Cart total is above ₹2,000 and needs an extra confirmation.")
    first = groups[0] if groups else None
    return {
        "id": cart["id"],
        "user_id": user["id"],
        # Legacy fields: the first group's restaurant (or None when empty).
        "restaurant_id": first["restaurant_id"] if first else None,
        "restaurant_name": first["restaurant_name"] if first else None,
        "restaurant_open": first["restaurant_open"] if first else None,
        "items": items,
        "groups": groups,
        "restaurants": _restaurants_summary(groups),
        "restaurant_count": len(groups),
        "item_count": sum(i["quantity"] for i in items),
        "subtotal": subtotal,
        "delivery_fee": delivery_fee,
        "total": total,
        "eta_minutes": eta,
        "warnings": warnings,
    }


def _assert_dish_orderable(
    user: dict[str, Any],
    dish: dict[str, Any],
    extras: Iterable[Any] | None = None,
    confirm_override: bool = False,
    already_overridden: bool = False,
) -> tuple[list[dict[str, Any]], str | None]:
    """Check closed/diet/allergen rules; return (extras, override_warning).

    Closed restaurants are refused always. Diet/allergen conflicts (dish
    or extras) are refused by default with GUARDRAIL_BLOCKED; with
    confirm_override=True — only after the user was warned and agreed —
    they are allowed and the returned warning text must be persisted on
    the cart/order line. already_overridden is for quantity-only edits
    and preview/place re-checks of a line the user already confirmed.
    """
    restaurant = restaurant_by_id()[dish["restaurant_id"]]
    if not restaurant["is_open"]:
        raise DomainError(
            "RESTAURANT_CLOSED",
            f"{restaurant['name']} is closed and cannot take orders.",
            409,
        )
    allowed = confirm_override or already_overridden
    # Validate extras first (unknown/unsuitable extras are never
    # overridable); conflicting extras follow the same warn-not-block rule.
    snapshots = normalise_extras(
        user, dish, extras, confirm_override=allowed
    )
    reasons = conflict_reasons(user, dish, snapshots)
    if reasons and not allowed:
        raise DomainError(
            "GUARDRAIL_BLOCKED",
            f"Blocked by guardrails: {dish['name']} "
            + "; ".join(reasons)
            + ". Warn the user and only retry with confirm_override=true "
            "after they explicitly agree.",
            422,
        )
    return snapshots, override_warning_text(dish, reasons)


def _sync_cart_restaurant(conn: sqlite3.Connection, cart_id: str) -> None:
    """Keep the legacy carts.restaurant_id = first group's restaurant."""
    row = conn.execute(
        "SELECT dish_id FROM cart_items WHERE cart_id = ? ORDER BY rowid LIMIT 1",
        (cart_id,),
    ).fetchone()
    restaurant_id = (
        dish_by_id()[row["dish_id"]]["restaurant_id"] if row else None
    )
    conn.execute(
        "UPDATE carts SET restaurant_id = ?, updated_at = ? WHERE id = ?",
        (restaurant_id, iso(utcnow()), cart_id),
    )


def add_to_cart(
    user: dict[str, Any],
    dish_id: str,
    quantity: int = 1,
    extras: Iterable[Any] | None = None,
    confirm_override: bool = False,
) -> dict[str, Any]:
    """Add a dish from any restaurant; carts may span restaurants."""
    if quantity < 1 or quantity > 50:
        raise DomainError("INVALID_QUANTITY", "Quantity must be between 1 and 50.")
    dish = dish_by_id().get(dish_id)
    if not dish:
        raise DomainError("DISH_NOT_FOUND", f"No dish with id {dish_id}.", 404)
    snapshots, warning = _assert_dish_orderable(
        user, dish, extras, confirm_override=confirm_override
    )
    line_key = cart_line_key(dish_id, snapshots)
    with connect() as conn:
        cart = _active_cart_row(conn, user["id"])
        conn.execute(
            """INSERT INTO cart_items
                   (cart_id,dish_id,quantity,extras,line_key,override_warning)
               VALUES (?,?,?,?,?,?)
               ON CONFLICT(cart_id,line_key)
               DO UPDATE SET quantity = quantity + excluded.quantity,
                   override_warning = COALESCE(
                       excluded.override_warning, cart_items.override_warning)""",
            (cart["id"], dish_id, quantity, json.dumps(snapshots),
             line_key, warning),
        )
        _sync_cart_restaurant(conn, cart["id"])
        conn.commit()
    return cart_view(user)


def _find_cart_line(conn, cart_id: str, dish_id: str, line_key: str | None):
    if line_key:
        return conn.execute(
            "SELECT * FROM cart_items WHERE cart_id = ? AND line_key = ?",
            (cart_id, line_key),
        ).fetchone()
    rows = conn.execute(
        "SELECT * FROM cart_items WHERE cart_id = ? AND dish_id = ? "
        "ORDER BY line_key",
        (cart_id, dish_id),
    ).fetchall()
    return rows[0] if rows else None


def update_cart_item(
    user: dict[str, Any],
    dish_id: str,
    quantity: int,
    line_key: str | None = None,
    extras: Iterable[Any] | None = None,
    confirm_override: bool = False,
) -> dict[str, Any]:
    if quantity < 0 or quantity > 50:
        raise DomainError("INVALID_QUANTITY", "Quantity must be between 0 and 50.")
    dish = dish_by_id().get(dish_id)
    if not dish and quantity > 0:
        raise DomainError("DISH_NOT_FOUND", f"No dish with id {dish_id}.", 404)
    with connect() as conn:
        cart = _active_cart_row(conn, user["id"])
        existing = _find_cart_line(conn, cart["id"], dish_id, line_key)
        if quantity == 0:
            if line_key:
                conn.execute(
                    "DELETE FROM cart_items WHERE cart_id = ? AND line_key = ?",
                    (cart["id"], line_key),
                )
            else:
                # No line specified: removing by dish removes that dish
                # entirely (explicit user action); other restaurants'
                # items are untouched.
                conn.execute(
                    "DELETE FROM cart_items WHERE cart_id = ? AND dish_id = ?",
                    (cart["id"], dish_id),
                )
        else:
            # Preserve existing extras when the caller only changed qty.
            if extras is None and existing:
                requested: Iterable[Any] = [
                    e["id"] for e in json.loads(existing["extras"] or "[]")
                ]
            else:
                requested = extras or []
            existing_warning = (
                existing["override_warning"]
                if existing and "override_warning" in existing.keys()
                else None
            )
            existing_extra_ids = (
                {e["id"] for e in json.loads(existing["extras"] or "[]")}
                if existing else set()
            )
            # A line the user already confirmed overriding may change
            # quantity, or drop extras, without re-confirming. Adding a
            # *new* conflicting extra still needs confirm_override.
            already_overridden = bool(existing_warning) and (
                set(extra_ids_of(requested)) <= existing_extra_ids
            )
            snapshots, warning = _assert_dish_orderable(
                user, dish, requested,
                confirm_override=confirm_override,
                already_overridden=already_overridden,
            )
            if (
                warning and already_overridden and existing_warning
                and not confirm_override
            ):
                # Keep the exact warning the user originally confirmed.
                # (If the conflict is gone, warning is None and clears.)
                warning = existing_warning
            new_key = cart_line_key(dish_id, snapshots)
            if existing and existing["line_key"] != new_key:
                clash = _find_cart_line(conn, cart["id"], dish_id, new_key)
                conn.execute(
                    "DELETE FROM cart_items WHERE cart_id = ? AND line_key = ?",
                    (cart["id"], existing["line_key"]),
                )
                if clash:
                    quantity += int(clash["quantity"])
                    if not warning and "override_warning" in clash.keys():
                        warning = clash["override_warning"]
            conn.execute(
                """INSERT INTO cart_items
                       (cart_id,dish_id,quantity,extras,line_key,override_warning)
                   VALUES (?,?,?,?,?,?)
                   ON CONFLICT(cart_id,line_key)
                   DO UPDATE SET quantity = excluded.quantity,
                                 extras = excluded.extras,
                                 override_warning = excluded.override_warning""",
                (cart["id"], dish_id, quantity, json.dumps(snapshots),
                 new_key, warning),
            )
        _sync_cart_restaurant(conn, cart["id"])
        conn.commit()
    return cart_view(user)


def set_cart_item_extras(
    user: dict[str, Any],
    dish_id: str,
    extras: Iterable[Any],
    line_key: str | None = None,
    confirm_override: bool = False,
) -> dict[str, Any]:
    cart = cart_view(user)
    item = next(
        (i for i in cart["items"]
         if i["dish_id"] == dish_id and (not line_key or i["line_key"] == line_key)),
        None,
    )
    if not item:
        raise DomainError("CART_ITEM_NOT_FOUND", "That dish is not in your cart.", 404)
    return update_cart_item(
        user, dish_id, item["quantity"], line_key=item["line_key"],
        extras=extras, confirm_override=confirm_override,
    )


def remove_from_cart(
    user: dict[str, Any], dish_id: str, line_key: str | None = None
) -> dict[str, Any]:
    return update_cart_item(user, dish_id, 0, line_key=line_key)


def clear_cart(user: dict[str, Any]) -> dict[str, Any]:
    with connect() as conn:
        cart = _active_cart_row(conn, user["id"])
        conn.execute("DELETE FROM cart_items WHERE cart_id = ?", (cart["id"],))
        conn.execute(
            "UPDATE carts SET restaurant_id = NULL, updated_at = ? WHERE id = ?",
            (iso(utcnow()), cart["id"]),
        )
        conn.commit()
    return cart_view(user)


def _cart_hash(cart: dict[str, Any]) -> str:
    """Confirmation hash covers groups, items, extras, overrides, total."""
    payload = json.dumps(
        {
            "restaurant_id": cart["restaurant_id"],
            "groups": [
                {
                    "restaurant_id": g["restaurant_id"],
                    "subtotal": g["subtotal"],
                    "delivery_fee": g["delivery_fee"],
                    "total": g["total"],
                    "items": sorted(i["line_key"] for i in g["items"]),
                }
                for g in cart.get("groups") or []
            ],
            "items": sorted(
                (
                    i["line_key"], i["dish_id"], i["restaurant_id"],
                    i["quantity"],
                    json.dumps(i.get("extras") or [], sort_keys=True),
                    bool(i.get("overridden")), i.get("override_warning"),
                    i["line_total"],
                )
                for i in cart["items"]
            ),
            "subtotal": cart["subtotal"],
            "delivery_fee": cart["delivery_fee"],
            "total": cart["total"],
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def preview_order(user: dict[str, Any]) -> dict[str, Any]:
    cart = cart_view(user)
    if not cart["items"]:
        raise DomainError("CART_EMPTY", "Your cart is empty; add a dish before previewing.")
    # Re-check every guardrail at preview time, not only at add time.
    # Lines flagged overridden were already warned about and confirmed;
    # anything newly conflicting (e.g. profile changed) still blocks.
    for item in cart["items"]:
        _assert_dish_orderable(
            user, dish_by_id()[item["dish_id"]],
            [e["id"] for e in item.get("extras") or []],
            already_overridden=bool(item.get("overridden")),
        )
    confirmation_id = "cnf_" + secrets.token_urlsafe(24)
    expires = utcnow() + timedelta(minutes=CONFIRMATION_TTL_MINUTES)
    with connect() as conn:
        conn.execute(
            """INSERT INTO confirmations
               (id,user_id,cart_id,cart_hash,total,expires_at,used_at,created_at)
               VALUES (?,?,?,?,?,?,NULL,?)""",
            (
                confirmation_id, user["id"], cart["id"], _cart_hash(cart),
                cart["total"], iso(expires), iso(utcnow()),
            ),
        )
        conn.commit()
    return {
        "confirmation_id": confirmation_id,
        "expires_at": iso(expires),
        "cart": cart,
        "total": cart["total"],
        "eta_minutes": cart["eta_minutes"],
        "requires_high_value_confirmation": cart["total"] > HIGH_VALUE_LIMIT,
        # cart warnings already include every override warning.
        "warnings": list(cart["warnings"]),
        "groups": cart["groups"],
        "restaurants": cart["restaurants"],
        "restaurant_count": cart["restaurant_count"],
        "next_step": (
            "Ask the user to confirm this exact preview, then call place_order "
            "with this confirmation_id. Above ₹2,000 also pass confirm_high_value=true "
            "only after asking again."
        ),
    }


def _order_view(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    rows = conn.execute(
        "SELECT * FROM order_items WHERE order_id = ? ORDER BY rowid",
        (row["id"],),
    ).fetchall()
    user_row = conn.execute(
        "SELECT * FROM users WHERE id = ?", (row["user_id"],)
    ).fetchone()
    user = public_user(user_row) if user_row else None
    items = []
    for i in rows:
        dish = dish_by_id().get(i["dish_id"], {})
        restaurant = restaurant_by_id().get(dish.get("restaurant_id"), {})
        extras = json.loads(i["extras"] or "[]")
        override_warning = (
            i["override_warning"] if "override_warning" in i.keys() else None
        ) or None
        eta = (
            dish_view(user, dish)["eta_minutes"]
            if user and dish else row["eta_minutes"]
        )
        items.append({
            "dish_id": i["dish_id"],
            "name": i["name"],
            "restaurant_id": dish.get("restaurant_id") or row["restaurant_id"],
            "restaurant_name": restaurant.get("name"),
            "quantity": i["quantity"],
            "line_key": i["line_key"] or i["dish_id"],
            "unit_price": i["unit_price"],
            "extras": extras,
            "extras_total": extras_total(extras),
            "unit_total": i["unit_price"] + extras_total(extras),
            "line_total": (i["unit_price"] + extras_total(extras)) * i["quantity"],
            "veg_type": i["veg_type"],
            "jain_friendly": bool(i["jain_friendly"]),
            "allergens": json.loads(i["allergens"] or "[]"),
            "spice_level": dish.get("spice_level"),
            "eta_minutes": eta,
            "overridden": bool(override_warning),
            "override_warning": override_warning,
        })
    groups = group_items_by_restaurant(items)
    first = groups[0] if groups else None
    return {
        "id": row["id"],
        "user_id": row["user_id"],
        # Legacy fields: first group's restaurant.
        "restaurant_id": first["restaurant_id"] if first else row["restaurant_id"],
        "restaurant_name": first["restaurant_name"] if first else None,
        "restaurant_open": first["restaurant_open"] if first else None,
        "status": row["status"],
        "items": items,
        "groups": groups,
        "restaurants": _restaurants_summary(groups),
        "restaurant_count": len(groups),
        "item_count": sum(i["quantity"] for i in items),
        "subtotal": row["subtotal"],
        "delivery_fee": sum(g["delivery_fee"] for g in groups),
        "total": row["total"],
        "eta_minutes": row["eta_minutes"],
        "warnings": [
            i["override_warning"] for i in items if i["override_warning"]
        ],
        "delivery_address": row["delivery_address"],
        "city": row["city"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "status_history": json.loads(row["status_history"] or "[]"),
    }


def _refresh_order_status(conn: sqlite3.Connection, row: sqlite3.Row) -> sqlite3.Row:
    if row["status"] in {"DELIVERED", "CANCELLED"}:
        return row
    step_seconds = max(5, int(os.environ.get("ORDER_STEP_SECONDS", "45")))
    elapsed = (utcnow() - parse_iso(row["created_at"])).total_seconds()
    stage_index = min(len(ORDER_STAGES) - 1, int(elapsed // step_seconds))
    new_status = ORDER_STAGES[stage_index]
    if new_status == row["status"]:
        return row
    history = json.loads(row["status_history"] or "[]")
    known = {h["status"] for h in history}
    for stage in ORDER_STAGES[: stage_index + 1]:
        if stage not in known:
            history.append({"status": stage, "at": iso(utcnow())})
    conn.execute(
        "UPDATE orders SET status = ?, updated_at = ?, status_history = ? WHERE id = ?",
        (new_status, iso(utcnow()), json.dumps(history), row["id"]),
    )
    conn.commit()
    return conn.execute("SELECT * FROM orders WHERE id = ?", (row["id"],)).fetchone()


def place_order(
    user: dict[str, Any],
    confirmation_id: str,
    confirm_high_value: bool = False,
) -> dict[str, Any]:
    if not confirmation_id:
        raise DomainError(
            "CONFIRMATION_REQUIRED",
            "place_order requires a valid confirmation_id from preview_order.",
            422,
        )
    cart = cart_view(user)
    with connect() as conn:
        confirmation = conn.execute(
            "SELECT * FROM confirmations WHERE id = ?", (confirmation_id,)
        ).fetchone()
        if not confirmation or confirmation["user_id"] != user["id"]:
            raise DomainError(
                "CONFIRMATION_INVALID",
                "That confirmation_id is not valid for this user. Preview the order again.",
                422,
            )
        if confirmation["used_at"]:
            raise DomainError(
                "CONFIRMATION_USED",
                "That confirmation_id has already been used. Preview the order again.",
                409,
            )
        if parse_iso(confirmation["expires_at"]) <= utcnow():
            raise DomainError(
                "CONFIRMATION_EXPIRED",
                "That confirmation_id has expired. Preview the order again.",
                422,
            )
        if confirmation["cart_id"] != cart["id"] or confirmation["cart_hash"] != _cart_hash(cart):
            raise DomainError(
                "CART_CHANGED",
                "The cart changed after preview. Preview the updated cart and confirm again.",
                409,
            )
        if cart["total"] > HIGH_VALUE_LIMIT and not confirm_high_value:
            raise DomainError(
                "HIGH_VALUE_CONFIRMATION_REQUIRED",
                "This order is above ₹2,000. Ask the user again, then call place_order with confirm_high_value=true.",
                422,
            )
        for item in cart["items"]:
            _assert_dish_orderable(
                user, dish_by_id()[item["dish_id"]],
                [e["id"] for e in item.get("extras") or []],
                already_overridden=bool(item.get("overridden")),
            )

        order_id = "ord_" + uuid.uuid4().hex[:16]
        now = iso(utcnow())
        history = [{"status": "PLACED", "at": now}]
        conn.execute(
            """INSERT INTO orders
               (id,user_id,restaurant_id,status,subtotal,total,eta_minutes,
                delivery_address,city,created_at,updated_at,status_history)
               VALUES (?,?,?,'PLACED',?,?,?,?,?,?,?,?)""",
            (
                order_id, user["id"], cart["restaurant_id"], cart["subtotal"],
                cart["total"], cart["eta_minutes"] or 30, user["address"],
                user["city"], now, now, json.dumps(history),
            ),
        )
        for item in cart["items"]:
            dish = dish_by_id()[item["dish_id"]]
            conn.execute(
                """INSERT INTO order_items
                   (order_id,dish_id,name,quantity,unit_price,veg_type,
                    jain_friendly,allergens,extras,line_key,override_warning)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    order_id, dish["id"], dish["name"], item["quantity"],
                    int(dish["price"]), dish["veg_type"],
                    1 if dish["jain_friendly"] else 0, json.dumps(dish["allergens"]),
                    json.dumps(item.get("extras") or []), item["line_key"],
                    item.get("override_warning"),
                ),
            )
        conn.execute(
            "UPDATE confirmations SET used_at = ? WHERE id = ?", (now, confirmation_id)
        )
        conn.execute(
            "UPDATE carts SET status = 'checked_out', updated_at = ? WHERE id = ?",
            (now, cart["id"]),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        return _order_view(conn, row)


def track_order(user: dict[str, Any], order_id: str) -> dict[str, Any]:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM orders WHERE id = ? AND user_id = ?", (order_id, user["id"])
        ).fetchone()
        if not row:
            raise DomainError("ORDER_NOT_FOUND", "No order with that id for this user.", 404)
        row = _refresh_order_status(conn, row)
        return _order_view(conn, row)


def list_orders(user: dict[str, Any], limit: int = 20) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM orders WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
            (user["id"], max(1, min(limit, 100))),
        ).fetchall()
        return [_order_view(conn, _refresh_order_status(conn, row)) for row in rows]


def cancel_order(user: dict[str, Any], order_id: str) -> dict[str, Any]:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM orders WHERE id = ? AND user_id = ?", (order_id, user["id"])
        ).fetchone()
        if not row:
            raise DomainError("ORDER_NOT_FOUND", "No order with that id for this user.", 404)
        row = _refresh_order_status(conn, row)
        if row["status"] in {"OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"}:
            raise DomainError(
                "ORDER_NOT_CANCELLABLE",
                f"An order that is {row['status']} cannot be cancelled.",
                409,
            )
        history = json.loads(row["status_history"] or "[]")
        history.append({"status": "CANCELLED", "at": iso(utcnow())})
        conn.execute(
            "UPDATE orders SET status = 'CANCELLED', updated_at = ?, status_history = ? WHERE id = ?",
            (iso(utcnow()), json.dumps(history), order_id),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        return _order_view(conn, row)


# --------------------------------------------------------------------------
# Preference memory, suggestions and group orders (bonus features)
# --------------------------------------------------------------------------

def usual_order(user: dict[str, Any]) -> dict[str, Any] | None:
    orders = [o for o in list_orders(user, 50) if o["status"] != "CANCELLED"]
    if not orders:
        return None
    counts: dict[str, int] = {}
    latest: dict[str, dict[str, Any]] = {}
    for order in orders:
        key = order["restaurant_id"]
        counts[key] = counts.get(key, 0) + 1
        latest.setdefault(key, order)
    # Most-ordered first restaurant; its latest order may span several.
    order = latest[max(counts, key=lambda k: counts[k])]
    return {
        "restaurant_id": order["restaurant_id"],
        "restaurant_name": order["restaurant_name"],
        "restaurants": order["restaurants"],
        "restaurant_count": order["restaurant_count"],
        "groups": order["groups"],
        "times_ordered": counts[order["restaurant_id"]],
        "items": order["items"],
        "total": order["total"],
    }


def suggestions(user: dict[str, Any], hour: int | None = None) -> list[dict[str, Any]]:
    hour = utcnow().hour if hour is None else hour
    # India time is UTC+5:30; callers may pass a local hour explicitly.
    if hour < 11:
        meal, prompt = "breakfast", "Order a light breakfast under ₹250"
    elif hour < 16:
        meal, prompt = "lunch", "Order a balanced lunch under ₹350"
    elif hour < 19:
        meal, prompt = "evening snack", "Order an evening snack under ₹200"
    else:
        meal, prompt = "dinner", "Order dinner under ₹400"
    out = [{
        "title": f"{meal.title()} idea",
        "reason": "Based on the time of day and your saved diet, allergens and city.",
        "prompt": prompt,
    }]
    usual = usual_order(user)
    if usual:
        out.append({
            "title": f"Your usual from {usual['restaurant_name']}?",
            "reason": f"You have ordered from there {usual['times_ordered']} time(s).",
            "prompt": "Order my usual",
        })
    safe = search_dishes(user, max_price=int(user["budget"]), limit=1)
    if safe:
        dish = safe[0]
        out.append({
            "title": dish["name"],
            "reason": f"Top-rated safe option near you, ₹{dish['price']}, about {dish['eta_minutes']} minutes.",
            "prompt": f"Order {dish['name']}",
        })
    return out


def create_group(user: dict[str, Any], name: str) -> dict[str, Any]:
    code = secrets.token_urlsafe(6).replace("-", "").replace("_", "")[:8].upper()
    with connect() as conn:
        conn.execute(
            "INSERT INTO groups (code,host_user_id,name,restaurant_id,created_at) VALUES (?,?,?,NULL,?)",
            (code, user["id"], name.strip() or "Group order", iso(utcnow())),
        )
        conn.commit()
    return get_group(code)


def get_group(code: str) -> dict[str, Any]:
    init_db()
    with connect() as conn:
        group = conn.execute("SELECT * FROM groups WHERE code = ?", (code.upper(),)).fetchone()
        if not group:
            raise DomainError("GROUP_NOT_FOUND", "No group order with that code.", 404)
        rows = conn.execute(
            "SELECT * FROM group_items WHERE group_code = ? ORDER BY rowid",
            (code.upper(),),
        ).fetchall()
        vote_rows = conn.execute(
            "SELECT * FROM group_votes WHERE group_code = ? ORDER BY dish_id, guest_name",
            (code.upper(),),
        ).fetchall()
        host = conn.execute("SELECT * FROM users WHERE id = ?", (group["host_user_id"],)).fetchone()
    host_user = public_user(host)
    votes_by_dish: dict[str, list[str]] = {}
    for vote in vote_rows:
        votes_by_dish.setdefault(vote["dish_id"], []).append(vote["guest_name"])
    items = []
    total = 0
    per_person: dict[str, dict[str, Any]] = {}
    for row in rows:
        dish = dish_by_id()[row["dish_id"]]
        line_total = int(dish["price"]) * int(row["quantity"])
        total += line_total
        voters = votes_by_dish.get(dish["id"], [])
        override_warning = (
            row["override_warning"]
            if "override_warning" in row.keys() else None
        ) or None
        items.append({
            "dish_id": dish["id"],
            "name": dish["name"],
            "restaurant_id": dish["restaurant_id"],
            "restaurant_name": restaurant_by_id()[dish["restaurant_id"]]["name"],
            "guest_name": row["guest_name"],
            "quantity": int(row["quantity"]),
            "unit_price": int(dish["price"]),
            "extras": [],
            "extras_total": 0,
            "unit_total": int(dish["price"]),
            "line_total": line_total,
            "eta_minutes": dish_view(host_user, dish)["eta_minutes"],
            "safe_for_host": is_safe(host_user, dish),
            "overridden": bool(override_warning),
            "override_warning": override_warning,
            "vote_count": len(voters),
            "voters": voters,
        })
        person = per_person.setdefault(
            row["guest_name"],
            {"name": row["guest_name"], "total": 0, "item_count": 0, "items": []},
        )
        person["total"] += line_total
        person["item_count"] += int(row["quantity"])
        person["items"].append(dish["name"])
    # Vote-only options: dishes friends voted for but nobody added yet.
    item_dish_ids = {i["dish_id"] for i in items}
    vote_options = []
    for dish_id, voters in sorted(
        votes_by_dish.items(), key=lambda kv: (-len(kv[1]), kv[0])
    ):
        dish = dish_by_id().get(dish_id)
        if not dish:
            continue
        vote_options.append({
            "dish_id": dish_id,
            "name": dish["name"],
            "restaurant_id": dish["restaurant_id"],
            "restaurant_name": restaurant_by_id()[dish["restaurant_id"]]["name"],
            "unit_price": int(dish["price"]),
            "vote_count": len(voters),
            "voters": voters,
            "already_added": dish_id in item_dish_ids,
            "safe_for_host": is_safe(host_user, dish),
            "overridden": False,
            "override_warning": None,
        })
    members = sorted(
        {i["guest_name"] for i in items}
        | {v["guest_name"] for v in vote_rows}
    )
    equal_share = round(total / len(per_person)) if per_person else 0
    split = {
        "total": total,
        "member_count": len(per_person),
        "equal_share": equal_share,
        "per_person": sorted(per_person.values(), key=lambda x: x["name"].lower()),
        "note": (
            "Each person pays for the dishes beside their name. "
            "If everyone shares everything, split the total equally."
        ),
    }
    groups = group_items_by_restaurant(items)
    first = groups[0] if groups else None
    return {
        "code": group["code"],
        "name": group["name"],
        "host_user_id": group["host_user_id"],
        # Legacy fields: first group's restaurant (or None when empty).
        "restaurant_id": first["restaurant_id"] if first else None,
        "restaurant_name": first["restaurant_name"] if first else None,
        "restaurant_open": first["restaurant_open"] if first else None,
        "items": items,
        "groups": groups,
        "restaurants": _restaurants_summary(groups),
        "restaurant_count": len(groups),
        "item_count": sum(i["quantity"] for i in items),
        "subtotal": total,
        "delivery_fee": sum(g["delivery_fee"] for g in groups),
        "eta_minutes": max(
            (g["eta_minutes"] for g in groups if g["eta_minutes"] is not None),
            default=None,
        ),
        "warnings": [
            i["override_warning"] for i in items if i["override_warning"]
        ],
        "votes": vote_options,
        "vote_options": vote_options,
        "members": members,
        "total": total,
        "split": split,
        "share_path": f"/?group={group['code']}",
    }


def add_group_item(
    code: str, dish_id: str, quantity: int = 1, guest_name: str = "Guest",
    confirm_override: bool = False,
) -> dict[str, Any]:
    """Add to a shared group order; several restaurants are welcome."""
    if quantity < 1 or quantity > 50:
        raise DomainError("INVALID_QUANTITY", "Quantity must be between 1 and 50.")
    dish = dish_by_id().get(dish_id)
    if not dish:
        raise DomainError("DISH_NOT_FOUND", f"No dish with id {dish_id}.", 404)
    with connect() as conn:
        group = conn.execute("SELECT * FROM groups WHERE code = ?", (code.upper(),)).fetchone()
        if not group:
            raise DomainError("GROUP_NOT_FOUND", "No group order with that code.", 404)
        host = public_user(
            conn.execute("SELECT * FROM users WHERE id = ?", (group["host_user_id"],)).fetchone()
        )
        # The host's allergen/diet warnings apply to the shared cart too:
        # refused by default, allowed only with confirm_override=True.
        _snapshots, warning = _assert_dish_orderable(
            host, dish, confirm_override=confirm_override
        )
        conn.execute(
            """INSERT INTO group_items
                   (group_code,dish_id,guest_name,quantity,override_warning)
               VALUES (?,?,?,?,?)
               ON CONFLICT(group_code,dish_id,guest_name)
               DO UPDATE SET quantity = quantity + excluded.quantity,
                   override_warning = COALESCE(
                       excluded.override_warning,
                       group_items.override_warning)""",
            (code.upper(), dish_id, guest_name.strip() or "Guest",
             quantity, warning),
        )
        first = conn.execute(
            "SELECT dish_id FROM group_items WHERE group_code = ? "
            "ORDER BY rowid LIMIT 1",
            (code.upper(),),
        ).fetchone()
        conn.execute(
            "UPDATE groups SET restaurant_id = ? WHERE code = ?",
            (
                dish_by_id()[first["dish_id"]]["restaurant_id"]
                if first else None,
                code.upper(),
            ),
        )
        conn.commit()
    return get_group(code)


def vote_group_item(
    code: str, dish_id: str, guest_name: str = "Guest",
    confirm_override: bool = False,
) -> dict[str, Any]:
    """One vote per person per dish; voting again keeps a single vote."""
    init_db()
    dish = dish_by_id().get(dish_id)
    if not dish:
        raise DomainError("DISH_NOT_FOUND", f"No dish with id {dish_id}.", 404)
    name = guest_name.strip() or "Guest"
    with connect() as conn:
        group = conn.execute(
            "SELECT * FROM groups WHERE code = ?", (code.upper(),)
        ).fetchone()
        if not group:
            raise DomainError("GROUP_NOT_FOUND", "No group order with that code.", 404)
        host = public_user(
            conn.execute(
                "SELECT * FROM users WHERE id = ?", (group["host_user_id"],)
            ).fetchone()
        )
        _assert_dish_orderable(
            host, dish, confirm_override=confirm_override
        )
        conn.execute(
            """INSERT OR IGNORE INTO group_votes
               (group_code,dish_id,guest_name,created_at) VALUES (?,?,?,?)""",
            (code.upper(), dish_id, name, iso(utcnow())),
        )
        conn.commit()
    return get_group(code)


def remove_group_vote(
    code: str, dish_id: str, guest_name: str = "Guest"
) -> dict[str, Any]:
    init_db()
    with connect() as conn:
        group = conn.execute(
            "SELECT * FROM groups WHERE code = ?", (code.upper(),)
        ).fetchone()
        if not group:
            raise DomainError("GROUP_NOT_FOUND", "No group order with that code.", 404)
        conn.execute(
            "DELETE FROM group_votes WHERE group_code = ? AND dish_id = ? "
            "AND guest_name = ?",
            (code.upper(), dish_id, guest_name.strip() or "Guest"),
        )
        conn.commit()
    return get_group(code)
