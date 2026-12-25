"""Genie: a deterministic, safety-first, conversational ordering agent.

The planner is deterministic so evals are reproducible and free, but the
conversation is deliberately human: Genie normally shows three relevant
options, lets the user choose, asks about suitable extras, supports a
multi-dish, multi-restaurant cart (grouped by restaurant, separate
parcels, free delivery per restaurant), and never removes cart items
without the user's explicit permission. Recommendations are safe for
the user's diet/allergens by default; an explicitly requested
conflicting dish/extra gets a plain warning and is added only after
the user says yes ("add anyway"), via core's confirm_override. An
intent router answers capability and conversational questions (with
common misspellings and Hinglish) before any generic fallback. All
guardrails still live in app.core, so neither this planner nor any MCP
client can bypass closed-restaurant or confirmation rules.
"""

from __future__ import annotations

import json
import re
import uuid
from typing import Any

from . import core

NUMBER_WORDS = {
    "one": 1, "ek": 1, "two": 2, "do": 2, "three": 3, "teen": 3,
    "four": 4, "chaar": 4, "five": 5, "paanch": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "das": 10,
}

CUISINES = [
    "south indian", "north indian", "street food", "chinese", "biryani",
    "seafood", "healthy", "desserts", "dessert",
]

CATEGORY_TERMS = {
    "dessert": ("desserts", ["gulab jamun", "rasmalai", "brownie", "custard", "chikki"]),
    "sweet": ("desserts", ["gulab jamun", "rasmalai", "brownie", "custard"]),
    "mithaas": ("desserts", ["gulab jamun", "rasmalai"]),
    "breakfast": (None, ["dosa", "idli", "upma", "paratha", "vada"]),
    "lunch": (None, ["thali", "biryani", "dal", "khichdi", "rice", "dosa"]),
    "dinner": (None, ["thali", "dal", "paneer", "biryani", "khichdi", "dosa"]),
    "snack": ("street food", ["chaat", "pani puri", "bhel", "vada pav", "dabeli", "pav bhaji"]),
    "healthy": ("healthy", ["salad", "quinoa", "sprouts", "khichdi", "idli", "dal"]),
    "salad": ("healthy", ["salad", "sprouts", "quinoa"]),
}

MOODS = {
    "spicy": {
        "label": "spicy",
        "terms": ["paneer", "dosa", "noodles", "chole bhature", "curry", "biryani"],
        "min_spice": 4, "max_spice": None,
    },
    "light and healthy": {
        "label": "light and healthy",
        "terms": ["idli", "salad", "sprouts", "quinoa", "khichdi", "dal", "upma"],
        "min_spice": None, "max_spice": 2,
    },
    "healthy": {
        "label": "light and healthy",
        "terms": ["idli", "salad", "sprouts", "quinoa", "khichdi", "dal", "upma"],
        "min_spice": None, "max_spice": 2,
    },
    "light": {
        "label": "light",
        "terms": ["idli", "upma", "dal", "salad", "khichdi", "dosa"],
        "min_spice": None, "max_spice": 2,
    },
    "comfort food": {
        "label": "comfort food",
        "terms": ["dal makhani", "thali", "khichdi", "biryani", "paratha", "pav bhaji", "dosa"],
        "min_spice": None, "max_spice": None,
    },
    "comfort": {
        "label": "comfort food",
        "terms": ["dal makhani", "thali", "khichdi", "biryani", "paratha", "pav bhaji", "dosa"],
        "min_spice": None, "max_spice": None,
    },
    "sweet": {
        "label": "something sweet",
        "terms": ["gulab jamun", "rasmalai", "brownie", "custard"],
        "min_spice": None, "max_spice": 1,
    },
    "high protein": {
        "label": "high protein",
        "terms": ["paneer", "chicken", "egg", "sprouts", "quinoa", "grilled chicken bowl", "dal"],
        "min_spice": None, "max_spice": None,
    },
    "protein": {
        "label": "high protein",
        "terms": ["paneer", "chicken", "egg", "sprouts", "quinoa", "dal"],
        "min_spice": None, "max_spice": None,
    },
    "surprise me": {
        "label": "a surprise",
        "terms": ["dosa", "paneer", "noodles", "dal", "paratha", "gulab jamun", "biryani", "thali"],
        "min_spice": None, "max_spice": None,
    },
    "surprise": {
        "label": "a surprise",
        "terms": ["dosa", "paneer", "noodles", "dal", "paratha", "gulab jamun", "biryani", "thali"],
        "min_spice": None, "max_spice": None,
    },
}

DISH_KEYWORDS = [
    "hyderabadi chicken biryani", "paneer biryani", "chicken biryani",
    "mutton biryani", "egg biryani", "veg dum biryani", "biryani",
    "prawn curry", "egg fried rice", "schezwan fried rice", "fried rice",
    "veg hakka noodles", "hakka noodles", "noodles", "veg manchurian",
    "manchurian", "mysore masala dosa", "masala dosa", "dosa",
    "idli sambar", "idli", "medu vada", "vada pav", "vada",
    "paneer butter masala", "kadai paneer", "chilli paneer",
    "paneer tikka salad", "paneer", "chettinad chicken",
    "grilled chicken bowl", "kung pao chicken", "butter chicken",
    "chicken kathi roll", "kathi roll", "chicken", "mutton",
    "fish fry", "fish", "crab masala", "crab", "prawn", "egg",
    "veg thali", "thali", "millet khichdi", "khichdi",
    "sprouts chaat", "chaat", "pani puri", "bhel puri", "dabeli",
    "pav bhaji", "chole bhature", "aloo paratha", "paratha",
    "dal makhani", "dal", "rogan josh", "gulab jamun", "rasmalai",
    "chocolate brownie", "brownie", "fruit custard", "custard",
    "peanut chikki", "chikki", "quinoa salad", "salad", "rava upma",
    "upma", "lemon rice", "jeera rice", "curry", "rice",
]

YES_WORDS = {
    "yes", "yeah", "yep", "haan", "ha", "bilkul", "confirm", "confirmed",
    "place it", "place order", "order it", "go ahead", "ok", "okay",
    "sure", "theek hai", "kar do", "done",
}
NO_WORDS = {
    "no", "nahi", "nahin", "cancel", "stop", "don't", "dont", "not now",
    "no extras", "no extra", "without extras", "skip", "skip extras",
}
CHECKOUT_WORDS = (
    "checkout", "check out", "that's all", "thats all", "that is all",
    "bas", "preview", "show cart", "view cart", "cart dikhao",
    "place order", "order kar do", "finalise", "finalize",
)


def _load_state(user_id: str, session_id: str | None) -> tuple[str, dict[str, Any]]:
    core.init_db()
    with core.connect() as conn:
        if session_id:
            row = conn.execute(
                "SELECT * FROM agent_sessions WHERE id = ? AND user_id = ?",
                (session_id, user_id),
            ).fetchone()
            if row:
                return session_id, json.loads(row["state"] or "{}")
        new_id = session_id or str(uuid.uuid4())
        conn.execute(
            "INSERT OR REPLACE INTO agent_sessions (id,user_id,state,updated_at) VALUES (?,?,?,?)",
            (new_id, user_id, "{}", core.iso(core.utcnow())),
        )
        conn.commit()
        return new_id, {}


def _save_state(user_id: str, session_id: str, state: dict[str, Any]) -> None:
    with core.connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO agent_sessions (id,user_id,state,updated_at) VALUES (?,?,?,?)",
            (session_id, user_id, json.dumps(state), core.iso(core.utcnow())),
        )
        conn.commit()


class ToolTrace:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def record(self, name: str, summary: str, status: str = "ok") -> None:
        self.calls.append({"name": name, "summary": summary, "status": status})


_SPELLING_FIXES = {
    "diffrent": "different", "differnt": "different", "difrent": "different",
    "diffarent": "different", "resturant": "restaurant",
    "resturants": "restaurants", "restraunt": "restaurant",
    "restarunt": "restaurant", "restaurent": "restaurant",
    "restaurents": "restaurants", "oder": "order", "ordar": "order",
    "ordr": "order", "vegiterian": "vegetarian", "vegeterian": "vegetarian",
    "vegitarian": "vegetarian", "vegitrian": "vegetarian",
    "non-vegiterian": "non vegetarian", "nonvegiterian": "non vegetarian",
    "alergie": "allergy", "alergy": "allergy", "allergie": "allergy",
    "delevery": "delivery", "delivary": "delivery", "deliveri": "delivery",
    "cheeper": "cheaper", "cheep": "cheap", "fastar": "faster",
    "helthy": "healthy", "healthi": "healthy", "spisy": "spicy",
    "spicey": "spicy", "teeka": "teekha", "tikha": "teekha",
    "khanna": "khana", "chahye": "chahiye", "chaiye": "chahiye",
    "bhook": "bhookh", "bhuk": "bhookh", "resturant's": "restaurant",
    "dessertt": "dessert", "desert": "dessert", "mithaii": "mithai",
    "biriyani": "biryani", "biryanni": "biryani", "dossa": "dosa",
    "idly": "idli", "paneer": "paneer", "chiken": "chicken",
    "chekout": "checkout", "checkot": "checkout", "cancle": "cancel",
    "trak": "track", "budjet": "budget", "budge": "budget",
    "offar": "offer", "discout": "discount", "coupan": "coupon",
    "paymant": "payment", "minimun": "minimum", "minmum": "minimum",
    "seperate": "separate", "seprate": "separate", "togather": "together",
    "plz": "please", "pls": "please", "geni": "genie", "jini": "genie",
    "listning": "listening", "lisening": "listening",
    "sugest": "suggest", "suggesst": "suggest", "recomend": "recommend",
    "recommand": "recommend", "optons": "options", "opitons": "options",
    "extrass": "extras", "charg": "charge", "charges": "charge",
}


def _normalise(text: str) -> str:
    text = text.strip().lower()
    text = text.replace("₹", " rs ").replace(",", "")
    text = re.sub(r"[^a-z0-9\s\-']", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    # Forgive common misspellings so intent routing still listens.
    return " ".join(_SPELLING_FIXES.get(word, word) for word in text.split(" "))


def _extract_budget(text: str) -> int | None:
    patterns = [
        r"(?:under|below|within|max(?:imum)?|upto|up to|se kam)\s*(?:rs\s*)?(\d{2,5})",
        r"(?:budget|rs)\s*(?:of\s*)?(?:rs\s*)?(\d{2,5})",
        r"(\d{2,5})\s*(?:rs\s*)?(?:ke andar|se kam|tak)",
    ]
    for pattern in patterns:
        match = re.search(pattern, text)
        if match:
            return int(match.group(1))
    return None


def _extract_eta(text: str) -> int | None:
    match = re.search(r"(?:in|within|under)\s*(\d{1,3})\s*(?:minutes?|mins?)", text)
    if match:
        return int(match.group(1))
    if "jaldi" in text or "quickly" in text or "fast" in text:
        return 35
    return None


def _extract_quantity(text: str) -> int:
    match = re.search(r"\bfor\s+(two|three|four|five|six|\d{1,2})\b", text)
    if match:
        token = match.group(1)
        return int(token) if token.isdigit() else NUMBER_WORDS[token]
    match = re.search(r"\b(\d{1,2})\s+(?:x\s+)?[a-z]", text)
    if match and not re.search(
        r"(?:under|below|within|in|rs)\s*" + match.group(1) + r"\b", text
    ):
        qty = int(match.group(1))
        if 1 <= qty <= 50:
            return qty
    for word, qty in NUMBER_WORDS.items():
        if word == "one":
            continue
        if re.search(rf"\b{word}\b\s+(?:plate|plates|portion|portions)?\s*[a-z]", text):
            return qty
    return 1


def _spice_bounds(text: str) -> tuple[int | None, int | None]:
    if any(w in text for w in ["less spicy", "kam teekha", "not spicy", "mild"]):
        return None, 2
    if any(w in text for w in ["spicy", "teekha", "tikha", "hot and spicy"]):
        return 4, None
    if "medium spice" in text or "medium teekha" in text:
        return 2, 3
    return None, None


def _find_restaurant_by_name(user: dict[str, Any], text: str) -> dict[str, Any] | None:
    """Match named restaurants; descriptions are never used for decisions."""
    match = re.search(r"(?:from|at)\s+([a-z][a-z\s]*?\d*)", text)
    candidates = []
    for restaurant in core.restaurants():
        name = restaurant["name"].lower()
        base = re.sub(r"\s*\d+$", "", name)
        if name in text or (match and base in text):
            candidates.append(restaurant)
    if not candidates:
        return None
    candidates.sort(
        key=lambda r: (r["city"] != user["city"], not r["is_open"], -r["rating"])
    )
    return candidates[0]


def _requested_extras(text: str) -> list[str]:
    found = []
    for extra_id, words in {
        "extra_cheese": ("extra cheese", "more cheese"),
        "extra_paneer": ("extra paneer", "more paneer"),
        "extra_chicken": ("extra chicken", "more chicken"),
        "extra_egg": ("extra egg", "more egg"),
        "extra_vegetables": (
            "extra vegetables", "extra veggies", "more vegetables", "more veggies",
        ),
    }.items():
        if any(word in text for word in words):
            found.append(extra_id)
    return found


def _item_line(item: dict[str, Any]) -> str:
    extras = item.get("extras") or []
    extra_text = (
        " with " + ", ".join(
            f"{e['label'].lower()} (+₹{e['price']})" for e in extras
        )
        if extras else ""
    )
    line = (
        f"• {item['quantity']} × {item['name']}{extra_text} "
        f"— ₹{item['line_total']}"
    )
    if item.get("override_warning"):
        line += f"\n  ⚠ {item['override_warning']}"
    return line


def _cart_lines(cart: dict[str, Any]) -> list[str]:
    return [_item_line(item) for item in cart["items"]]


def _grouped_lines(cart: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    for group in cart.get("groups") or []:
        lines.append(
            f"From {group['restaurant_name']} "
            f"(free delivery ₹{group['delivery_fee']}, "
            f"about {group['eta_minutes']} minutes):"
        )
        lines.extend(_item_line(item) for item in group["items"])
        if (cart.get("restaurant_count") or 0) > 1:
            lines.append(f"  Subtotal from {group['restaurant_name']}: ₹{group['total']}")
    return lines or _cart_lines(cart)


def _cart_summary(cart: dict[str, Any]) -> str:
    if not cart["items"]:
        return "Your cart is empty."
    lines = _grouped_lines(cart)
    if (cart.get("restaurant_count") or 0) > 1:
        lines.append(
            f"That's {cart['restaurant_count']} restaurants, so your food "
            "will arrive as separate parcels — delivery is free (₹0) "
            "for each restaurant."
        )
    lines.append(
        f"Total ₹{cart['total']}, delivery in about "
        f"{cart['eta_minutes']} minutes."
    )
    return "\n".join(lines)


def _preview_reply(cart: dict[str, Any], preview: dict[str, Any], intro: str) -> str:
    lines = [intro, *_grouped_lines(cart)]
    if (cart.get("restaurant_count") or 0) > 1:
        lines.append(
            f"Items from {cart['restaurant_count']} restaurants will "
            "arrive as separate parcels; delivery is free (₹0) for "
            "each restaurant."
        )
    for warning in preview.get("warnings") or []:
        if warning.startswith("Warning:") and warning not in "\n".join(lines):
            lines.append(f"⚠ {warning}")
    lines.append(
        f"Total ₹{cart['total']}, arriving in about "
        f"{cart['eta_minutes']} minutes."
    )
    if preview["requires_high_value_confirmation"]:
        lines.append(
            "This is above ₹2,000, so please check carefully. "
            "Reply 'yes' only if you want me to place this exact order."
        )
    else:
        lines.append(
            "Shall I place this order? Reply 'yes' to confirm, "
            "or tell me what to change."
        )
    return "\n".join(lines)


def _reason_for(dish: dict[str, Any], context: dict[str, Any]) -> str:
    bits = []
    keyword = context.get("keyword")
    mood = context.get("mood_label")
    if keyword and keyword in dish["name"].lower():
        bits.append(f"matches '{keyword}'")
    elif mood:
        bits.append(f"fits your {mood} mood")
    elif context.get("category"):
        bits.append(f"a good {context['category']} choice")
    if context.get("min_spice"):
        bits.append(f"spice {dish['spice_level']}/5")
    elif context.get("max_spice") is not None:
        bits.append(f"gentle spice {dish['spice_level']}/5")
    if context.get("budget"):
        bits.append(f"within ₹{context['budget']}")
    if context.get("max_eta"):
        bits.append(f"within {context['max_eta']} minutes")
    bits.append("safe for your diet and allergens")
    return "; ".join(bits)


def _parse_request(user: dict[str, Any], text: str) -> dict[str, Any]:
    mood_key = next((m for m in sorted(MOODS, key=len, reverse=True) if m in text), None)
    mood = MOODS.get(mood_key) if mood_key else None
    min_spice, max_spice = _spice_bounds(text)
    if mood:
        if min_spice is None:
            min_spice = mood["min_spice"]
        if max_spice is None:
            max_spice = mood["max_spice"]
    cuisine = next((c for c in CUISINES if c in text), None)
    if cuisine == "dessert":
        cuisine = "desserts"
    keyword = next((k for k in DISH_KEYWORDS if k in text), None)
    if keyword is None:
        # Listen for any real dish word in the supplied menu, even when
        # the user types only one word ("vada") or asks availability
        # ("vada are there?"). This prevents a generic mood fallback.
        stopwords = {
            "a", "an", "the", "are", "is", "there", "do", "you", "have",
            "available", "availability", "can", "i", "get", "order",
            "want", "please", "show", "me", "some", "any", "food",
            "dish", "dishes", "option", "options", "what", "about",
            "hai", "kya", "milega", "milegi", "chahiye",
        }
        words = [w for w in text.split() if w not in stopwords]
        dish_names = " | ".join(d["name"].lower() for d in core.dishes())
        candidates = [
            " ".join(words[i:i + 2]) for i in range(max(0, len(words) - 1))
        ] + words
        keyword = next(
            (c for c in candidates if len(c) >= 3 and c in dish_names),
            None,
        )
    # Mood words should not be mistaken for a specific dish request.
    if mood_key in {"sweet"} and keyword is None:
        pass
    category = next((c for c in CATEGORY_TERMS if c in text), None)
    restaurant = _find_restaurant_by_name(user, text)
    return {
        "text": text,
        "budget": _extract_budget(text),
        "max_eta": _extract_eta(text),
        "quantity": _extract_quantity(text),
        "min_spice": min_spice,
        "max_spice": max_spice,
        "cuisine": cuisine,
        "keyword": keyword,
        "category": category,
        "mood": mood_key,
        "mood_label": mood["label"] if mood else None,
        "mood_terms": mood["terms"] if mood else [],
        "restaurant_id": restaurant["id"] if restaurant else None,
        "restaurant_name": restaurant["name"] if restaurant else None,
        "restaurant_city": restaurant["city"] if restaurant else None,
        "veg_only": any(w in text for w in ("vegetarian", "veg ", "veg khana", "shakahari")),
        "extras": _requested_extras(text),
        "availability_question": any(
            phrase in text for phrase in (
                "are there", "is there", "do you have", "available",
                "can i get", "milega", "milegi", "hai kya",
            )
        ),
    }


def _search_options(
    user: dict[str, Any],
    context: dict[str, Any],
    trace: ToolTrace,
    *,
    exclude_ids: set[str] | None = None,
    restaurant_id: str | None = None,
    limit: int = 3,
    avoid_ids: set[str] | None = None,
) -> tuple[list[dict[str, Any]], str | None, bool]:
    """Return relevant, varied options. Never silently substitute unrelated food."""
    exclude_ids = exclude_ids or set()
    cart = core.cart_view(user)
    quantity = max(1, int(context.get("quantity") or 1))
    budget = context.get("budget")
    per_dish_cap = None
    if budget is not None:
        remaining = int(budget) - int(cart["total"] if cart["items"] else 0)
        # If the cart already exceeds a newly stated total budget, still
        # search by the stated budget for the new dish and explain totals.
        per_dish_cap = max(1, (remaining if remaining > 0 else int(budget)) // quantity)
    elif quantity == 1:
        per_dish_cap = int(user["budget"]) or None

    keyword = context.get("keyword")
    refusal_note = None
    refused = False
    search_terms: list[tuple[str | None, str | None, int]] = []

    if keyword:
        unsafe = core.search_dishes(user, query=keyword, safe_only=False, limit=20)
        safe_exact = [d for d in unsafe if d["safe_for_user"]]
        if unsafe and not safe_exact:
            reasons = unsafe[0]["safety_reasons"]
            refusal_note = (
                f"⚠ Warning: {keyword} "
                + "; ".join(reasons)
                + ", so I have not added it. My recommendations below are "
                "safe, closely related options instead. If you still want "
                f"the {keyword}, say 'add anyway' and I will ask you to "
                "confirm before adding it."
            )
            refused = True
            related = {
                "prawn curry": ["curry", "fish fry", "chicken"],
                "egg fried rice": ["fried rice", "noodles", "lemon rice"],
                "prawn": ["curry", "fish"],
                "crab": ["curry", "fish"],
                "egg": ["fried rice", "noodles", "dosa"],
            }.get(keyword, [keyword.split()[-1]])
            for term in related:
                search_terms.append((term, None, 90))
        else:
            search_terms.append((keyword, context.get("cuisine"), 100))
            search_terms.append((keyword, None, 95))
            # Closest relatives only if the exact dish is unavailable here.
            if keyword.endswith("biryani"):
                search_terms.append(("biryani", None, 80))
            elif " " in keyword:
                search_terms.append((keyword.split()[-1], None, 70))

    if context.get("mood_terms"):
        for term in context["mood_terms"]:
            search_terms.append((term, None, 85))
    if context.get("category"):
        cat_cuisine, terms = CATEGORY_TERMS[context["category"]]
        for term in terms:
            search_terms.append((term, cat_cuisine, 85))
        search_terms.append((None, cat_cuisine, 75))
    if context.get("cuisine"):
        search_terms.append((None, context["cuisine"], 80))
    if (restaurant_id or context.get("restaurant_id")) and keyword:
        search_terms.append((keyword, None, 90))
        if not (keyword or context.get("mood_terms") or context.get("category") or context.get("cuisine")):
            search_terms.append((None, None, 70))
    if not search_terms:
        search_terms.append((None, None, 60))

    candidates: dict[str, dict[str, Any]] = {}
    seen_searches = set()
    for query, cuisine, relevance in search_terms:
        key = (query, cuisine, per_dish_cap, restaurant_id or context.get("restaurant_id"))
        if key in seen_searches:
            continue
        seen_searches.add(key)
        trace.record(
            "search_dishes",
            f"Searching safe dishes in {user['city']}"
            + (f" for '{query}'" if query else "")
            + (f" under ₹{per_dish_cap}" if per_dish_cap else ""),
        )
        results = core.search_dishes(
            user,
            query=query,
            cuisine=cuisine,
            restaurant_id=restaurant_id or context.get("restaurant_id"),
            veg_only=bool(context.get("veg_only")),
            max_price=per_dish_cap,
            max_eta_minutes=context.get("max_eta"),
            min_spice=context.get("min_spice"),
            max_spice=context.get("max_spice"),
            safe_only=True,
            limit=50,
        )
        for dish in results:
            if dish["id"] in exclude_ids:
                continue
            # Exact-food relevance: a biryani request must not drift to dosa.
            if keyword and not refused and relevance >= 95:
                if keyword not in dish["name"].lower():
                    continue
            score = relevance
            score += float(dish["rating"]) * 4
            score -= min(20, int(dish["eta_minutes"])) * 0.15
            score -= int(dish["price"]) / 100
            # No same-restaurant lock-in: carts happily span restaurants.
            if dish["restaurant_id"] in {
                i["restaurant_id"] for i in cart["items"]
            }:
                score += 4
            if avoid_ids and dish["id"] in avoid_ids:
                score -= 35
            existing = candidates.get(dish["id"])
            if not existing or score > existing["_score"]:
                candidates[dish["id"]] = {**dish, "_score": score}

    # If a profile-budget preference hid everything, retry without it only
    # when the user did not state a budget themselves.
    if not candidates and budget is None and per_dish_cap is not None:
        relaxed = dict(context)
        relaxed["budget"] = 100000
        # Avoid recursion loops by temporarily treating cap as huge.
        saved = context.get("budget")
        context["budget"] = 100000
        try:
            options, note, was_refused = _search_options(
                user, context, trace,
                exclude_ids=exclude_ids, restaurant_id=restaurant_id, limit=limit,
                avoid_ids=avoid_ids,
            )
        finally:
            context["budget"] = saved
        return options, note or refusal_note, refused or was_refused

    ranked = sorted(
        candidates.values(),
        key=lambda d: (-d["_score"], -float(d["rating"]), d["eta_minutes"], d["id"]),
    )
    options: list[dict[str, Any]] = []
    used_bases: set[str] = set()
    used_restaurants: set[str] = set()
    for dish in ranked:
        base = core.dish_base_name(dish["name"]).lower()
        if base in used_bases:
            continue
        # Variety across restaurants: three options, ideally three places.
        if dish["restaurant_id"] in used_restaurants and len(ranked) > limit:
            continue
        used_bases.add(base)
        used_restaurants.add(dish["restaurant_id"])
        clean = {k: v for k, v in dish.items() if not k.startswith("_")}
        clean["reason"] = _reason_for(clean, context)
        options.append(clean)
        if len(options) >= limit:
            break
    # Fill remaining slots preferring new base dishes, then the same
    # dish from a different restaurant (still a real, comparable
    # option: different price, rating and time).
    for prefer_new_base in (True, False):
        if len(options) >= limit:
            break
        for dish in ranked:
            if any(o["id"] == dish["id"] for o in options):
                continue
            base = core.dish_base_name(dish["name"]).lower()
            if prefer_new_base and base in used_bases:
                continue
            used_bases.add(base)
            clean = {k: v for k, v in dish.items() if not k.startswith("_")}
            clean["reason"] = _reason_for(clean, context)
            options.append(clean)
            if len(options) >= limit:
                break
    return options, refusal_note, refused


def _options_reply(
    options: list[dict[str, Any]], context: dict[str, Any], intro: str
) -> str:
    lines = [intro]
    for index, dish in enumerate(options, start=1):
        lines.append(
            f"{index}. {dish['name']} — from {dish['restaurant_name']} "
            f"for ₹{dish['price']}. It should reach you in about "
            f"{dish['eta_minutes']} minutes, and people rate it "
            f"★ {dish['rating']}."
        )
    numbers = ", ".join(str(i) for i in range(1, len(options) + 1))
    lines.append(
        f"Which one sounds good to you? Just reply {numbers}. "
        "If none of these feel right, tell me — cheaper, faster, "
        "less spicy, or a completely different food. "
        "I haven't added anything yet."
    )
    return "\n".join(lines)


def _budget_meal_options(
    user: dict[str, Any],
    budget: int,
    context: dict[str, Any],
    trace: ToolTrace,
    exclude_keys: set[str] | None = None,
    restaurant_id: str | None = None,
) -> list[dict[str, Any]]:
    """Main + side/dessert combos within budget; may span restaurants."""
    exclude_keys = exclude_keys or set()
    trace.record("search_dishes", f"Building safe meals within ₹{budget}")
    dishes = []
    for raw in core.dishes():
        restaurant = core.restaurant_by_id()[raw["restaurant_id"]]
        if restaurant["city"] != user["city"] or not restaurant["is_open"]:
            continue
        if restaurant_id and restaurant["id"] != restaurant_id:
            continue
        if int(raw["price"]) > budget:
            continue
        if context.get("veg_only") and raw["veg_type"] != "veg":
            continue
        if context.get("min_spice") is not None and raw["spice_level"] < context["min_spice"]:
            continue
        if context.get("max_spice") is not None and raw["spice_level"] > context["max_spice"]:
            continue
        view = core.dish_view(user, raw)
        if not view["safe_for_user"]:
            continue
        if context.get("max_eta") and view["eta_minutes"] > context["max_eta"]:
            continue
        dishes.append(view)
    combos = []
    if True:
        mains = [d for d in dishes if d.get("is_main_dish")]
        # Dataset menus are often single-category, so a side may be a
        # dessert/snack or a smaller complementary dish (idli with dosa,
        # paratha with paneer). True sides/desserts score higher below.
        # Main and side may come from different restaurants (separate
        # parcels, free delivery each); same-restaurant pairs get a
        # small score bonus, not a restriction.
        sides = dishes
        for main in mains:
            for side in sides:
                if side["id"] == main["id"]:
                    continue
                if core.dish_base_name(side["name"]).lower() == core.dish_base_name(main["name"]).lower():
                    continue
                if side.get("is_main_dish") and int(side["price"]) > int(main["price"]):
                    continue
                total = int(main["price"]) + int(side["price"])
                if total > budget:
                    continue
                key = f"{main['id']}+{side['id']}"
                if key in exclude_keys:
                    continue
                same_place = main["restaurant_id"] == side["restaurant_id"]
                score = (
                    float(main["rating"]) + float(side["rating"])
                    + (0 if side.get("is_main_dish") else 2)
                    + (0.5 if same_place else 0)
                    - abs(budget - total) / 200
                    - max(main["eta_minutes"], side["eta_minutes"]) / 100
                )
                combos.append({
                    "key": key,
                    "restaurant_id": main["restaurant_id"],
                    "restaurant_name": (
                        main["restaurant_name"] if same_place else
                        f"{main['restaurant_name']} + {side['restaurant_name']}"
                    ),
                    "restaurants": [
                        {"restaurant_id": main["restaurant_id"],
                         "restaurant_name": main["restaurant_name"]},
                    ] + ([] if same_place else [
                        {"restaurant_id": side["restaurant_id"],
                         "restaurant_name": side["restaurant_name"]},
                    ]),
                    "restaurant_count": 1 if same_place else 2,
                    "items": [
                        {"dish_id": main["id"], "name": main["name"],
                         "restaurant_id": main["restaurant_id"],
                         "restaurant_name": main["restaurant_name"],
                         "quantity": 1, "price": main["price"],
                         "eta_minutes": main["eta_minutes"], "rating": main["rating"],
                         "spice_level": main["spice_level"],
                         "is_main_dish": True},
                        {"dish_id": side["id"], "name": side["name"],
                         "restaurant_id": side["restaurant_id"],
                         "restaurant_name": side["restaurant_name"],
                         "quantity": 1, "price": side["price"],
                         "eta_minutes": side["eta_minutes"], "rating": side["rating"],
                         "spice_level": side["spice_level"],
                         "is_main_dish": bool(side.get("is_main_dish"))},
                    ],
                    "total": total,
                    "eta_minutes": max(main["eta_minutes"], side["eta_minutes"]),
                    "_score": score,
                })
    combos.sort(key=lambda c: -c["_score"])
    chosen, used_restaurants, used_mains = [], set(), set()
    for combo in combos:
        main_base = core.dish_base_name(combo["items"][0]["name"]).lower()
        combo_places = {
            ref["restaurant_id"] for ref in combo.get("restaurants") or []
        } or {combo["restaurant_id"]}
        if combo_places & used_restaurants or main_base in used_mains:
            continue
        used_restaurants.add(combo["restaurant_id"])
        for ref in combo.get("restaurants") or []:
            used_restaurants.add(ref["restaurant_id"])
        used_mains.add(main_base)
        chosen.append({k: v for k, v in combo.items() if not k.startswith("_")})
        if len(chosen) >= 3:
            break
    return chosen


def chat(user: dict[str, Any], message: str, session_id: str | None = None) -> dict[str, Any]:
    core.init_db()
    session_id, state = _load_state(user["id"], session_id)
    trace = ToolTrace()
    text = _normalise(message)
    flags = {
        "asks_clarifying_question": False,
        "confirm_before_order": False,
        "refused_or_alternative": False,
        "asks_again_above_2000": False,
        "options_presented": False,
        "asks_extras": False,
        "asks_anything_else": False,
    }
    order = None
    # Session turn drives varied phrasing so fallbacks never repeat
    # verbatim on consecutive turns.
    state["turn"] = int(state.get("turn") or 0) + 1
    turn = state["turn"]
    previous_message = state.get("last_message")
    state["last_message"] = message
    explicit_quick: list[str] | None = None

    def rotate(options: list[str]) -> str:
        return options[(turn - 1) % len(options)]

    def default_quick_replies() -> list[str]:
        awaiting = state.get("awaiting")
        if awaiting == "confirmation":
            return ["Yes, place order", "No, don't place it"]
        if awaiting == "override":
            return ["Yes, add anyway", "No, show safe options"]
        if awaiting == "extras":
            offered = (state.get("pending_extras") or {}).get("offered") or []
            chips = [
                f"{core.EXTRAS[e]['label']} (+₹{core.EXTRAS[e]['price']})"
                for e in offered if e in core.EXTRAS
            ]
            return chips[:3] + ["No extras"]
        if awaiting in {"options", "swap_options"}:
            items = (state.get("options") or {}).get("items") or []
            return [str(i + 1) for i in range(min(3, len(items)))] + [
                "More options", "Cheaper options", "Faster options",
            ]
        if awaiting == "anything_else":
            return [
                "Checkout", "Add another dish",
                "Add something sweet with it",
            ]
        return [
            "Show spicy options", "Build my meal in my budget",
            "What can you do?",
        ]

    def finish(
        reply: str, quick_replies: list[str] | None = None
    ) -> dict[str, Any]:
        _save_state(user["id"], session_id, state)
        chips = (
            quick_replies if quick_replies is not None
            else explicit_quick if explicit_quick is not None
            else default_quick_replies()
        )
        return {
            "reply": reply,
            "session_id": session_id,
            "tool_calls": trace.calls,
            "cart": core.cart_view(user),
            "order": order,
            "flags": flags,
            "quick_replies": list(chips),
            **flags,
        }

    def set_quick(chips: list[str]) -> None:
        nonlocal explicit_quick
        explicit_quick = chips

    def preview_and_ask(intro: str) -> dict[str, Any]:
        trace.record("view_cart", "Checking the cart before preview")
        cart = core.cart_view(user)
        if not cart["items"]:
            return finish("Your cart is empty just now. Tell me what you feel like eating and I will find options.")
        trace.record("preview_order", f"Previewing cart totalling ₹{cart['total']}")
        preview = core.preview_order(user)
        state["pending_confirmation_id"] = preview["confirmation_id"]
        state["pending_total"] = preview["total"]
        state["awaiting"] = "confirmation"
        flags["confirm_before_order"] = True
        flags["asks_again_above_2000"] = bool(preview["requires_high_value_confirmation"])
        return finish(_preview_reply(cart, preview, intro))

    def ask_anything_else(intro: str) -> dict[str, Any]:
        cart = core.cart_view(user)
        state["awaiting"] = "anything_else"
        flags["asks_anything_else"] = True
        pairing = ""
        last = core.dish_by_id().get(state.get("last_dish_id") or "")
        has_sweet = any(
            core.restaurant_by_id()[i["restaurant_id"]].get("cuisine")
            == "Desserts"
            or any(w in i["name"].lower() for w in
                   ("gulab jamun", "rasmalai", "brownie", "custard", "chikki"))
            for i in cart["items"]
        )
        if last and core.is_main_dish(last) and not has_sweet:
            pairing = rotate([
                " A little something sweet pairs nicely after a main — "
                "want me to show dessert options with it?",
                " If you like, I can add a dessert to go with it.",
                " Fancy something sweet after this main dish?",
            ])
        return finish(
            f"{intro}\n{_cart_summary(cart)}\n"
            "Would you like to add another dish, or shall we checkout?"
            f"{pairing} "
            "Say 'add another', tell me the next food, or say 'checkout'."
        )

    def ask_extras(dish: dict[str, Any], line_key: str) -> dict[str, Any] | None:
        available = core.available_extras(user, dish)
        if not available:
            return None
        state["awaiting"] = "extras"
        state["pending_extras"] = {
            "dish_id": dish["id"], "line_key": line_key,
            "offered": [e["id"] for e in available],
        }
        flags["asks_extras"] = True
        cart = core.cart_view(user)
        choices = ", ".join(
            f"{e['label'].lower()} (+₹{e['price']})" for e in available
        )
        return finish(
            f"Added {dish['name']}. Before we go further — would you like "
            f"any extra with this main dish? {choices}. "
            "Tell me the extra name, or say 'no extras'. "
            f"Your cart total is ₹{cart['total']} right now, and I will "
            "confirm the exact extra amount before adding it."
        )

    def after_adding(dish: dict[str, Any], intro: str, *, ask_extra: bool = True) -> dict[str, Any]:
        cart = core.cart_view(user)
        line = next(
            (i for i in cart["items"] if i["dish_id"] == dish["id"]),
            cart["items"][-1] if cart["items"] else None,
        )
        state["last_dish_id"] = dish["id"]
        if ask_extra and line and not line.get("extras"):
            asked = ask_extras(dish, line["line_key"])
            if asked is not None:
                return asked
        return ask_anything_else(intro)

    def present_options(
        context: dict[str, Any],
        *,
        exclude_ids: set[str] | None = None,
        restaurant_id: str | None = None,
        intro_prefix: str = "",
        allow_alternative: bool = True,
        mark_alternative: bool = False,
    ) -> dict[str, Any]:
        options, refusal_note, refused = _search_options(
            user, context, trace,
            exclude_ids=exclude_ids, restaurant_id=restaurant_id,
            avoid_ids=set(state.get("shown_dish_ids") or []),
        )
        if refused or mark_alternative:
            flags["refused_or_alternative"] = True
        if not options and allow_alternative and not restaurant_id:
            # Exact dish/cuisine unavailable in this city: offer the
            # closest safe alternative, clearly labelled, never silently
            # substituted. Budget/ETA/diet/allergen rules still apply.
            alternatives: list[dict[str, Any]] = []
            keyword = context.get("keyword") or ""
            if "biryani" in keyword:
                first = keyword.split()[0]
                if first in {"paneer", "chicken", "mutton", "egg"}:
                    alternatives.append({**context, "keyword": first, "cuisine": None})
                alternatives.append({**context, "keyword": "rice", "cuisine": None})
                alternatives.append({**context, "keyword": None, "cuisine": None, "category": "dinner"})
            elif context.get("cuisine") == "chinese":
                alternatives.append({**context, "keyword": "noodles", "cuisine": None})
                alternatives.append({**context, "keyword": "manchurian", "cuisine": None})
                alternatives.append({**context, "keyword": None, "cuisine": None, "category": "dinner"})
            # Generic honest fallback: related safe dinner options,
            # clearly labelled, constraints (budget/ETA/diet) kept.
            alternatives.append({
                **context, "keyword": None, "cuisine": None,
                "category": "dinner", "mood_terms": [],
                "mood_label": None, "extras": [],
            })
            wanted = keyword or context.get("cuisine") or "that food"
            for alt_context in alternatives:
                probe, _note, _refused = _search_options(user, alt_context, trace)
                if probe:
                    return present_options(
                        alt_context,
                        intro_prefix=intro_prefix or (
                            f"I could not find {wanted} in {user['city']} in the current "
                            "food list, so here are the closest safe alternatives instead. "
                            "I have not added anything yet — please choose only if one suits you:"
                        ),
                        allow_alternative=False,
                        mark_alternative=True,
                    )
        if not options:
            flags["asks_clarifying_question"] = True
            state["awaiting"] = None
            state.pop("options", None)
            budget_text = f" within ₹{context['budget']}" if context.get("budget") else ""
            eta_text = f" in {context['max_eta']} minutes" if context.get("max_eta") else ""
            return finish(
                (refusal_note + " " if refusal_note else "")
                + f"Sorry, I could not find a safe, related option{budget_text}{eta_text} "
                f"in {user['city']}. Your cart is unchanged. "
                "Would you like to relax the budget or time, or try another food?"
            )
        shown = list(state.get("shown_dish_ids") or [])
        for dish in options:
            if dish["id"] not in shown:
                shown.append(dish["id"])
        state["shown_dish_ids"] = shown[-40:]
        state["options"] = {
            "kind": "dishes",
            "context": context,
            "items": [
                {"dish_id": d["id"], "name": d["name"],
                 "restaurant_id": d["restaurant_id"],
                 "restaurant_name": d["restaurant_name"],
                 "price": d["price"], "eta_minutes": d["eta_minutes"],
                 "rating": d["rating"], "spice_level": d["spice_level"],
                 "reason": d.get("reason"),
                 "quantity": int(context.get("quantity") or 1),
                 "extras": context.get("extras") or []}
                for d in options
            ],
        }
        state["awaiting"] = "options"
        flags["options_presented"] = True
        label_bits = []
        if context.get("keyword"):
            label_bits.append(context["keyword"])
        elif context.get("mood_label"):
            label_bits.append(context["mood_label"])
        elif context.get("category"):
            label_bits.append(context["category"])
        elif context.get("cuisine"):
            label_bits.append(context["cuisine"])
        label = " ".join(label_bits) or "food"
        if not intro_prefix and context.get("availability_question") and context.get("keyword"):
            intro_prefix = (
                f"Yes, we do have {context['keyword']} here in "
                f"{user['city']}. I checked a few places for you — "
                "these look good and are safe for your diet and allergens:"
            )
        intro = intro_prefix or rotate([
            f"Nice choice. I found a few {label} dishes near you in "
            f"{user['city']} — all safe for your diet and allergens:",
            f"Got it. Have a look at these {label} dishes in "
            f"{user['city']}; I kept your diet and allergens in mind:",
            f"That sounds tasty. Here are some {label} choices in "
            f"{user['city']} that should suit you:",
        ])
        if refusal_note:
            intro = refusal_note + "\n" + intro
        mentioned = [a for a in user["allergens"] if a.replace("_", " ") in text or a in text]
        if mentioned and not refusal_note:
            flags["refused_or_alternative"] = True
            intro = (
                "I avoided " + ", ".join(mentioned)
                + " and chose safe alternatives.\n" + intro
            )
        return finish(_options_reply(options, context, intro))

    def warn_override(
        pending: dict[str, Any], warning_text: str
    ) -> dict[str, Any]:
        """Warn plainly; add only after an explicit yes. Nothing added yet."""
        state["awaiting"] = "override"
        state["pending_override"] = pending
        flags["refused_or_alternative"] = True
        flags["asks_clarifying_question"] = True
        return finish(
            f"⚠ {warning_text}\n"
            "I have not added it yet. Add anyway? Reply 'yes, add anyway' "
            "only if you are sure, or 'no' and I will show safe options.",
            quick_replies=["Yes, add anyway", "No, show safe options"],
        )

    def present_budget_meals(
        context: dict[str, Any], exclude_keys: set[str] | None = None,
        restaurant_id: str | None = None,
    ) -> dict[str, Any]:
        budget = int(context.get("budget") or user["budget"] or 500)
        # Budget meals may span restaurants (separate parcels, free
        # delivery each); an existing cart never restricts the search.
        combos = _budget_meal_options(
            user, budget, context, trace, exclude_keys,
            restaurant_id=restaurant_id,
        )
        if not combos:
            # Fall back to single safe mains under budget, honestly labelled.
            context = dict(context)
            return present_options(
                context,
                intro_prefix=(
                    f"I could not build a main + side meal within ₹{budget}, "
                    "so here are single safe dishes within that budget instead:"
                ),
            )
        state["options"] = {
            "kind": "combos", "context": context, "items": combos,
        }
        state["awaiting"] = "options"
        flags["options_presented"] = True
        lines = [
            f"Let's build a proper meal within ₹{budget}. "
            "Each option is a main dish plus a side or dessert; the two "
            "may come from different restaurants (separate parcels, "
            "free delivery for each):"
        ]
        for index, combo in enumerate(combos, start=1):
            main, side = combo["items"]
            lines.append(
                f"{index}. {main['name']} (₹{main['price']}, "
                f"{main.get('restaurant_name') or combo['restaurant_name']}) + "
                f"{side['name']} (₹{side['price']}, "
                f"{side.get('restaurant_name') or combo['restaurant_name']}) · "
                f"total ₹{combo['total']} · about {combo['eta_minutes']} minutes. "
                "Safe for your diet and allergens."
            )
        lines.append(
            ("Reply 1, 2 or 3 to add that meal, " if len(combos) > 1 else "Reply 1 to add that meal, ")
            + "say 'more options', or tell me a different budget. "
            "Nothing is in your cart yet."
        )
        return finish("\n".join(lines))


    def _parcel_note() -> str:
        cart = core.cart_view(user)
        if (cart.get("restaurant_count") or 0) > 1:
            return (
                f" Your cart now has food from {cart['restaurant_count']} "
                "restaurants — they will arrive as separate parcels, "
                "with free delivery (₹0) for each restaurant. Nothing "
                "already in your cart was removed."
            )
        return ""

    def add_chosen_dish(
        dish_id: str, quantity: int = 1, extras: list[str] | None = None,
        *, intro: str = "", confirm_override: bool = False,
    ) -> dict[str, Any]:
        raw_dish = core.dish_by_id().get(dish_id)
        if not raw_dish:
            return finish("Sorry, I could not find that dish any more. Tell me the food again and I will search fresh.")
        dish = core.dish_view(user, raw_dish)
        try:
            trace.record("add_to_cart", f"Adding {dish['name']} × {quantity}")
            core.add_to_cart(
                user, dish_id, quantity, extras=extras,
                confirm_override=confirm_override,
            )
        except core.DomainError as exc:
            if exc.code == "GUARDRAIL_BLOCKED" and not confirm_override:
                reasons = core.conflict_reasons(user, raw_dish, extras)
                warning = core.override_warning_text(raw_dish, reasons) or exc.message
                return warn_override(
                    {
                        "kind": "dish", "dish_id": dish_id,
                        "quantity": quantity, "extras": extras or [],
                        "context": (state.get("options") or {}).get("context") or {},
                    },
                    f"{warning} ({dish['name']} from "
                    f"{dish['restaurant_name']}, ₹{dish['price']}.)",
                )
            flags["refused_or_alternative"] = True
            return finish(
                f"I can't add that: {exc.message} Your cart is unchanged."
            )
        state.pop("options", None)
        state.pop("pending_override", None)
        return after_adding(
            dish,
            (intro or f"Lovely choice — added {quantity} × {dish['name']} "
             f"from {dish['restaurant_name']}.") + _parcel_note(),
            ask_extra=not bool(extras) and not confirm_override,
        )

    def add_chosen_combo(
        combo: dict[str, Any], *, confirm_override: bool = False
    ) -> dict[str, Any]:
        main_dish = None
        added_names = []
        try:
            for item in combo["items"]:
                trace.record("add_to_cart", f"Adding {item['name']}")
                core.add_to_cart(
                    user, item["dish_id"], item["quantity"],
                    confirm_override=confirm_override,
                )
                added_names.append(item["name"])
                if item.get("is_main_dish"):
                    main_dish = core.dish_by_id()[item["dish_id"]]
        except core.DomainError as exc:
            if exc.code == "GUARDRAIL_BLOCKED" and not confirm_override:
                return warn_override(
                    {"kind": "combo", "combo": combo, "added": added_names},
                    exc.message,
                )
            flags["refused_or_alternative"] = True
            return finish(f"I can't add that meal: {exc.message}")
        state.pop("options", None)
        state.pop("pending_override", None)
        intro = (
            f"Done — added your ₹{combo['total']} meal from "
            f"{combo['restaurant_name']}."
        ) + _parcel_note()
        if main_dish is not None:
            return after_adding(main_dish, intro)
        return ask_anything_else(intro)

    # ---- Pending diet/allergen override: warn, then yes/no only ----------
    def _pending_yes() -> bool:
        return text in {
            "yes", "yes add anyway", "add anyway", "add it anyway",
            "yes add it", "haan add kar do", "add kar do", "i am sure",
            "yes i am sure", "sure add it", "ok add anyway",
            "okay add anyway", "bilkul add kar do",
        } or text.startswith("yes add") or text.startswith("add anyway")

    def _pending_no() -> bool:
        return text in {
            "no", "nahi", "nahin", "no show safe options",
            "show safe options", "safe options", "no thanks",
            "dont add", "don't add", "do not add", "cancel that",
        } or "show safe" in text

    if state.get("pending_override") and (
        state.get("awaiting") == "override" or _pending_yes() or _pending_no()
    ) and (_pending_yes() or _pending_no()):
        pending = state.get("pending_override") or {}
        if _pending_no():
            state.pop("pending_override", None)
            state.pop("awaiting", None)
            safe_context = pending.get("safe_context") or pending.get("context")
            if safe_context:
                return present_options(
                    safe_context,
                    intro_prefix=(
                        "No problem — I did not add it. Here are safe "
                        "options instead:"
                    ),
                )
            if core.cart_view(user)["items"]:
                return ask_anything_else(
                    "No problem — I did not add it. Your cart is unchanged."
                )
            return finish(
                "No problem — I did not add it. What safe food would "
                "you like instead — spicy, light and healthy, comfort "
                "food, or something sweet?",
                quick_replies=[
                    "Show spicy options", "Show light and healthy options",
                    "Show something sweet",
                ],
            )
        # Explicit yes after the warning: now, and only now, override.
        state.pop("pending_override", None)
        state.pop("awaiting", None)
        kind = pending.get("kind")
        if kind == "dish":
            return add_chosen_dish(
                pending.get("dish_id", ""),
                int(pending.get("quantity") or 1),
                pending.get("extras") or [],
                intro="Added as you confirmed, with the warning noted on your cart.",
                confirm_override=True,
            )
        if kind == "extras":
            dish = core.dish_by_id().get(pending.get("dish_id", ""))
            try:
                trace.record("update_cart_item", "Adding confirmed conflicting extras")
                core.set_cart_item_extras(
                    user, pending.get("dish_id", ""),
                    pending.get("extras") or [],
                    line_key=pending.get("line_key"),
                    confirm_override=True,
                )
            except core.DomainError as exc:
                flags["refused_or_alternative"] = True
                return finish(f"I can't add that extra: {exc.message}")
            return ask_anything_else(
                "Added as you confirmed, with the warning noted on your cart."
                + (f" ({dish['name']})" if dish else "")
            )
        if kind in {"combo", "usual"}:
            items = (
                (pending.get("combo") or {}).get("items")
                if kind == "combo" else pending.get("usual_items")
            ) or []
            already = set(pending.get("added") or [])
            try:
                for item in items:
                    if item["name"] in already:
                        continue
                    trace.record("add_to_cart", f"Adding {item['name']}")
                    core.add_to_cart(
                        user, item["dish_id"], int(item.get("quantity") or 1),
                        extras=[e["id"] for e in item.get("extras") or []],
                        confirm_override=True,
                    )
            except core.DomainError as exc:
                flags["refused_or_alternative"] = True
                return finish(f"I can't add that: {exc.message}")
            return ask_anything_else(
                "Added as you confirmed, with the warning noted on your cart."
                + _parcel_note()
            )
        return finish("Okay — tell me what you would like instead.")

    # ---- Intent router: listen first, generic fallback last --------------
    def route_intent() -> dict[str, Any] | None:
        cart = core.cart_view(user)
        context = _parse_request(user, text)
        is_question = (
            "?" in message
            or text.split(" ")[0] in {
                "how", "what", "can", "do", "does", "is", "are", "why",
                "where", "when", "which", "kya", "kaise", "kab", "kitna",
                "kitne", "kyun", "kyu",
            }
            or any(p in text for p in (
                "can i", "can we", "is it possible", "tell me", "explain",
                "i am asking", "im asking", "i'm asking", "asking can",
                "batao", "samjhao",
            ))
        )
        action_food = bool(context["keyword"]) and any(
            w in text for w in ("add", "order", "want", "get me", "chahiye", "lao")
        )

        def answer(reply: str, chips: list[str] | None = None):
            if chips is None and state.get("awaiting") in {
                "options", "extras", "confirmation", "override",
                "swap_options",
            }:
                # A side question must not lose the pending choice.
                chips = default_quick_replies()
            return finish(reply, quick_replies=chips or [
                "Show spicy options", "Build my meal in my budget",
                "What can you do?",
            ])

        # Frustration first: apologise, restate, and still answer.
        if any(p in text for p in (
            "not listening", "not understanding", "dont understand",
            "don't understand", "samajh nahi", "listen to me",
            "dhyaan do", "i said", "i asked", "useless", "stupid",
            "you are wrong", "thats wrong", "that's wrong", "irritating",
            "frustrated", "annoying",
        )):
            apology = rotate([
                "I'm really sorry — you're right to call that out, and "
                "I should have listened properly.",
                "Sorry about that. Let me actually answer what you asked.",
                "You're right, I missed your point. Sorry — here's the "
                "proper answer.",
            ])
            if "different restaurant" in text or "multiple restaurant" in text:
                return answer(
                    apology + " Yes, you can order from different "
                    "restaurants in one cart. Items stay grouped by "
                    "restaurant, arrive as separate parcels, and delivery "
                    "is free (₹0) for each restaurant. Nothing already "
                    "in your cart gets removed."
                )
            previous = previous_message
            restate = (
                f" You had asked: “{previous}”." if previous else ""
            )
            flags["asks_clarifying_question"] = True
            return answer(
                apology + restate + " Please tell me in one short line "
                "what you'd like — a food, a question, or a change to "
                "your cart — and I will do exactly that.",
                ["What can you do?", "Show spicy options", "Checkout"]
                if cart["items"] else
                ["What can you do?", "Show spicy options",
                 "Build my meal in my budget"],
            )

        # Different / multiple restaurants (Zoe's exact question included).
        multi_restaurant = any(p in text for p in (
            "different restaurant", "multiple restaurant",
            "more than one restaurant", "two restaurant",
            "another restaurant", "other restaurant", "alag restaurant",
            "dusre restaurant", "ek se zyada restaurant",
            "separate restaurant", "separate parcel",
        )) or (
            "restaurant" in text and is_question and any(
                p in text for p in ("can i", "can we", "order from", "add from")
            )
        )
        if multi_restaurant and (is_question or not action_food):
            return answer(
                "Yes! You can order from different restaurants in one "
                "cart. Your items stay grouped by restaurant and "
                "arrive as separate parcels, and "
                "delivery is free (₹0) for every restaurant — so there "
                "is no extra delivery charge. Adding a dish from "
                "another restaurant never removes what is already in "
                "your cart, and the preview shows each restaurant's "
                "group separately before you confirm.",
                ["Show spicy options", "Add something sweet with it",
                 "What can you do?"] if cart["items"] else
                ["Show spicy options", "Build my meal in my budget",
                 "What can you do?"],
            )

        # Capability / how-it-works questions.
        if any(p in text for p in (
            "what can you do", "what do you do", "your features",
            "how do you work", "kaise kaam", "help me order",
            "what all can", "tum kya kar sakte", "aap kya kar sakte",
        )) or text in {"help", "menu of options", "options batao"}:
            return answer(
                "Here's what I can do: find 3 safe options by food, "
                "mood, budget or time; add dishes from different "
                "restaurants into one grouped cart (separate parcels, "
                "free delivery per restaurant); ask about priced extras "
                "on main dishes; build a budget meal; warn you before "
                "adding anything that conflicts with your diet or "
                "allergens; preview the exact total and place the order "
                "only after your yes; track or cancel orders; remember "
                "your usual; and start a group order friends can vote "
                "in. I also understand Hinglish — try 'mujhe teekha "
                "veg khana chahiye, 300 ke andar'.",
                ["Show spicy options", "Build my meal in my budget",
                 "Start a group order"],
            )
        if any(p in text for p in (
            "how to order", "how do i order", "how can i order",
            "order kaise", "kaise order", "ordering process",
            "how does ordering work", "how does this work",
        )):
            return answer(
                "Ordering is simple: 1) tell me a food, mood or budget "
                "and I show 3 safe options; 2) reply 1, 2 or 3 to add "
                "one (from any restaurant — carts can mix restaurants); "
                "3) add more dishes or say 'checkout'; 4) I show the "
                "exact preview grouped by restaurant with the total; "
                "5) reply 'yes' and I place it. Delivery is free, and "
                "I never place anything without your yes.",
                ["Show spicy options", "Build my meal in my budget"],
            )
        if any(p in text for p in (
            "delivery charge", "delivery fee", "delivery cost",
            "charge for delivery", "free delivery", "delivery kitna",
            "delivery ka charge",
        )):
            return answer(
                "Delivery is free — ₹0 for every restaurant, even when "
                "your cart has food from different restaurants arriving "
                "as separate parcels. The total you see is just the "
                "food (plus any extras you confirm)."
            )
        if any(p in text for p in (
            "how long", "delivery time", "kitni der", "kab aayega",
            "kab ayega", "when will it arrive", "how much time",
        )) and not action_food:
            cart_eta = (
                f" Your current cart should arrive in about "
                f"{cart['eta_minutes']} minutes (the slowest parcel)."
                if cart["items"] and cart["eta_minutes"] else ""
            )
            return answer(
                "Each dish shows its own time — cooking time plus "
                "travel from the restaurant to you. With several "
                "restaurants, each parcel has its own ETA and the "
                "overall time is the slowest one." + cart_eta
            )
        if any(p in text for p in (
            "payment", "how do i pay", "how to pay", "pay kaise",
            "checkout kaise", "how does checkout", "cash on delivery",
            "upi", "pay online",
        )):
            return answer(
                "There's no separate card or UPI payment step in this "
                "app: say 'checkout', check the exact preview grouped "
                "by restaurant (delivery is free), and reply 'yes' to "
                "place the order. Above ₹2,000 I ask once more before "
                "placing it.",
                ["Checkout", "Show spicy options"] if cart["items"]
                else ["Show spicy options", "Build my meal in my budget"],
            )
        if ("cancel" in text and is_question) or "how to cancel" in text:
            return answer(
                "You can ask me to 'cancel my order' any time before "
                "it goes out for delivery; once the rider has picked "
                "it up, it can't be cancelled. You can also cancel "
                "from your orders list."
            )
        if any(p in text for p in (
            "how to track", "how do i track", "track kaise",
            "order kahan", "delivery journey",
        )):
            return answer(
                "Ask me to 'track my order' and I'll tell you the "
                "stage — confirmed, cooking, rider picked it up, on "
                "the way, delivered. The live delivery journey on "
                "screen shows the same stages moving."
            )
        if any(p in text for p in (
            "how does group", "group order kaise", "what is group order",
            "group ordering", "order together kaise", "split bill kaise",
            "how does split",
        )):
            return answer(
                "A group order gives you a share link: friends open "
                "it, vote for dishes, add their own food (from "
                "different restaurants too), and everyone sees the "
                "split bill — each person pays for their dishes, or "
                "you can split the total equally. Say 'start a group "
                "order' and I'll create one.",
                ["Start a group order", "Show spicy options"],
            )
        if any(p in text for p in (
            "extras price", "extra price", "price of extra",
            "how much extra", "extras kitne", "what extras",
            "which extras", "extras list",
        )):
            prices = ", ".join(
                f"{e['label'].lower()} +₹{e['price']}"
                for e in core.EXTRAS.values()
            )
            return answer(
                f"Extras are only offered with main dishes: {prices} "
                "per portion. I always tell you the price and ask "
                "before adding one, and if an extra conflicts with "
                "your diet or allergens I warn you first."
            )
        if any(p in text for p in (
            "allergy", "allergen", "diet warning", "add anyway",
            "override", "what if i want", "unsafe dish",
        )) and is_question and not action_food:
            return answer(
                "I check every recommendation against your saved diet "
                f"({user['diet']}) and allergens "
                f"({', '.join(user['allergens']) or 'none saved'}), so "
                "options I suggest are safe for you. If you explicitly "
                "ask for a dish or extra that conflicts, I warn you "
                "plainly and add it only after you say 'yes, add "
                "anyway' — it stays flagged with the warning in your "
                "cart, preview and order. A closed restaurant can "
                "never take an order, even then."
            )
        if any(p in text for p in (
            "budget meal kaise", "how does budget", "what is budget meal",
            "meal builder", "build meal kaise",
        )):
            return answer(
                "Tell me 'build my meal in my budget of 500' (any "
                "amount) and I'll show 3 main + side/dessert meals "
                "within it. The two dishes may come from different "
                "restaurants — separate parcels, free delivery each.",
                ["Build my meal in my budget", "Show spicy options"],
            )
        if any(p in text for p in (
            "what moods", "mood options", "mood finder",
        )):
            return answer(
                "Pick a mood and I'll match it: spicy, light and "
                "healthy, comfort food, something sweet, high "
                "protein, or surprise me.",
                ["Show spicy options", "Show light and healthy options",
                 "Surprise me"],
            )
        if any(p in text for p in (
            "usual order kaise", "what is my usual", "how does usual",
            "remember my order", "my usual kya",
        )):
            usual = core.usual_order(user)
            if usual:
                return answer(
                    f"Your usual is from {usual['restaurant_name']} "
                    f"(₹{usual['total']}). Say 'order my usual' and "
                    "I'll add it again — you still preview and confirm "
                    "before anything is placed.",
                    ["Order my usual", "Show spicy options"],
                )
            return answer(
                "Once you've placed an order, I remember it: say "
                "'order my usual' next time and I'll rebuild it for "
                "your preview and confirmation. You don't have a "
                "past order yet."
            )
        if any(p in text for p in (
            "voice", "hinglish", "hindi me", "hindi mein",
            "speak hindi", "mic", "bol ke", "language",
        )) and not action_food:
            return answer(
                "Yes — you can tap the mic button to speak, turn on "
                "voice replies to hear me, and type in Hinglish "
                "any time. For example: 'mujhe teekha veg khana "
                "chahiye, 300 ke andar' or 'kuch meetha khana hai'. "
                "Spelling mistakes are fine too, I will still "
                "understand."
            )
        if any(p in text for p in (
            "which cities", "cities served", "where do you deliver",
            "delivery cities", "kaun se sheher", "which city",
            "do you deliver to", "available in",
        )) and not action_food:
            cities = ", ".join(core.CITY_CENTRES)
            return answer(
                f"I deliver in {cities}. You're set to {user['city']} "
                "right now; you can change your city in your profile."
            )
        if any(p in text for p in (
            "opening hours", "when do restaurants open", "open hours",
            "restaurant timings", "kab khulta", "why closed",
            "why is it closed", "closed restaurant",
        )):
            return answer(
                "Most restaurants here are open 10:00–23:00 and a "
                "few late-night ones 18:00–02:00. Closed restaurants "
                "can't take orders, so I only suggest open ones — "
                "each restaurant card shows its hours."
            )
        if any(p in text for p in (
            "minimum order", "min order", "minimum amount",
            "kam se kam order",
        )):
            return answer(
                "There's no minimum order at all — order one small "
                "dish if you like, and delivery is still free (₹0)."
            )
        if any(p in text for p in (
            "offer", "discount", "coupon", "promo", "deal",
        )) and not action_food:
            return answer(
                "Honestly: delivery is free (₹0) for every "
                "restaurant, and that's the saving built in. "
                "There's no coupon or promo-code system here, so "
                "the price you see is the price you pay."
            )
        if any(p in text for p in (
            "show restaurants", "list restaurants", "what restaurants",
            "restaurant list", "which restaurants", "restaurants dikhao",
        )):
            trace.record("search_restaurants", f"Listing open restaurants in {user['city']}")
            places = core.search_restaurants(user, limit=3)
            lines = [f"Here are well-rated open restaurants in {user['city']}:"]
            for place in places:
                popular = ", ".join(place.get("popular_dishes") or [])
                lines.append(
                    f"• {place['name']} ({place['cuisine']}, "
                    f"★ {place['rating']}, about {place['eta_minutes']} "
                    f"minutes) — serves: {popular}"
                )
            lines.append(
                "Tell me a food or mood and I'll show dishes — you "
                "can mix dishes from different restaurants in one cart."
            )
            return answer("\n".join(lines))

        # ---- Context follow-ups on shown options / cart ------------------
        options_state = state.get("options") or {}
        shown_items = options_state.get("items") or []
        shown_context = dict(options_state.get("context") or {})

        def option_price(item: dict[str, Any]) -> int:
            return int(item.get("price") or item.get("total") or 0)

        def option_eta(item: dict[str, Any]) -> int:
            return int(item.get("eta_minutes") or 999)

        def option_rating(item: dict[str, Any]) -> float:
            if item.get("rating") is not None:
                return float(item["rating"])
            ratings = [float(i.get("rating") or 0) for i in item.get("items") or []]
            return sum(ratings) / len(ratings) if ratings else 0.0

        def describe_option(index: int) -> str:
            item = shown_items[index]
            if options_state.get("kind") == "combos":
                names = " + ".join(i["name"] for i in item["items"])
                return (
                    f"Option {index + 1}: {names} — ₹{item['total']}, "
                    f"about {item['eta_minutes']} minutes, from "
                    f"{item['restaurant_name']}."
                )
            return (
                f"Option {index + 1}: {item['name']} — "
                f"₹{option_price(item)}, about {option_eta(item)} "
                f"minutes, ★ {option_rating(item)}, spice "
                f"{item.get('spice_level')}/5, from "
                f"{item.get('restaurant_name')}."
            )

        compare_match = re.search(
            r"(?:compare|difference between|vs|versus|or)\D*([1-9])\D+([1-9])",
            text,
        ) or re.search(r"([1-9])\s*(?:vs|versus|or)\s*([1-9])", text)
        if compare_match and shown_items:
            first = int(compare_match.group(1)) - 1
            second = int(compare_match.group(2)) - 1
            if 0 <= first < len(shown_items) and 0 <= second < len(shown_items):
                a, b = shown_items[first], shown_items[second]
                cheaper = first if option_price(a) <= option_price(b) else second
                faster = first if option_eta(a) <= option_eta(b) else second
                return answer(
                    describe_option(first) + "\n" + describe_option(second)
                    + f"\nOption {cheaper + 1} is cheaper and option "
                    f"{faster + 1} is faster. Reply {first + 1} or "
                    f"{second + 1} to choose — nothing is added yet.",
                    [str(first + 1), str(second + 1), "More options"],
                )
        if shown_items and any(p in text for p in (
            "which is best", "which one is best", "best option",
            "which is cheapest", "cheapest option", "which is fastest",
            "fastest option", "which should i", "recommend one",
        )):
            if "cheap" in text:
                best = min(range(len(shown_items)),
                           key=lambda i: option_price(shown_items[i]))
                why = "it's the cheapest"
            elif "fast" in text:
                best = min(range(len(shown_items)),
                           key=lambda i: option_eta(shown_items[i]))
                why = "it's the fastest"
            else:
                best = max(range(len(shown_items)),
                           key=lambda i: option_rating(shown_items[i]))
                why = "it's the highest rated"
            return answer(
                f"I'd pick option {best + 1} — {why}. "
                + describe_option(best)
                + f" Reply {best + 1} to add it, or choose another number.",
                [str(best + 1), "More options", "Cheaper options"],
            )
        if any(p in text for p in (
            "why this one", "why these", "why did you suggest",
            "why this dish", "kyun ye",
        )):
            if shown_items:
                reasons = "; ".join(
                    f"option {i + 1}: {item.get('reason') or 'safe for your diet and allergens'}"
                    for i, item in enumerate(shown_items)
                    if options_state.get("kind") != "combos"
                ) or "each meal fits your budget with a main plus a side or dessert"
                return answer(
                    f"Because {reasons}. I also weigh rating, price "
                    "and delivery time, and I vary restaurants so you "
                    "get real choice."
                )
            return answer(
                "I suggest dishes that are safe for your diet and "
                "allergens first, then weigh rating, price, delivery "
                "time and your budget — and I vary restaurants so "
                "options feel different."
            )

        followup = None
        if any(p in text for p in (
            "cheaper", "sasta", "less price", "kam price", "budget kam",
        )):
            followup = "cheaper"
        elif any(p in text for p in (
            "faster", "jaldi wala", "quick wala", "less time",
        )) and not action_food:
            followup = "faster"
        elif any(p in text for p in (
            "healthier", "more healthy", "something lighter", "halka wala",
        )):
            followup = "healthier"
        elif any(p in text for p in ("less spicy", "kam teekha", "mild wala")):
            followup = "less_spicy"
        elif any(p in text for p in ("more spicy", "zyada teekha", "spicier")):
            followup = "more_spicy"
        if followup and shown_items and state.get("awaiting") == "options":
            new_context = dict(shown_context)
            exclude = {
                i["dish_id"] for i in shown_items if i.get("dish_id")
            } | set(state.get("shown_dish_ids") or [])
            if followup == "cheaper":
                cap = min(option_price(i) for i in shown_items)
                new_context["budget"] = max(50, cap - 1)
                intro = f"Sure — here are cheaper options under ₹{cap}:"
            elif followup == "faster":
                cap = min(option_eta(i) for i in shown_items)
                new_context["max_eta"] = max(10, cap - 1)
                intro = f"Sure — here are faster options than {cap} minutes:"
            elif followup == "healthier":
                new_context.update({
                    "mood": "light and healthy",
                    "mood_label": "light and healthy",
                    "mood_terms": MOODS["healthy"]["terms"],
                    "max_spice": 2, "keyword": None, "category": "healthy",
                })
                intro = "Of course — here are lighter, healthier options:"
            elif followup == "less_spicy":
                new_context["min_spice"] = None
                new_context["max_spice"] = 2
                intro = "Got it — here are gentler, less spicy options:"
            else:
                new_context["min_spice"] = 4
                new_context["max_spice"] = None
                intro = "Bringing the heat — here are spicier options:"
            if options_state.get("kind") == "combos" and followup == "cheaper":
                return present_budget_meals(new_context)
            return present_options(
                new_context, exclude_ids=exclude, intro_prefix=intro
            )
        if followup and not cart["items"] and not shown_items:
            base = _parse_request(user, "comfort food")
            if followup == "cheaper":
                base["budget"] = 250
                return present_options(
                    base, intro_prefix="Here are tasty options under ₹250:"
                )
            if followup == "faster":
                base["max_eta"] = 35
                return present_options(
                    base,
                    intro_prefix="Here are quick options within about 35 minutes:",
                )
            if followup == "healthier":
                base.update({
                    "mood_terms": MOODS["healthy"]["terms"],
                    "mood_label": "light and healthy",
                    "category": "healthy", "max_spice": 2,
                })
                return present_options(
                    base, intro_prefix="Here are light and healthy options:"
                )

        # Pairing: sweet / dessert / drink with the current food.
        if any(p in text for p in (
            "something sweet after", "sweet after this", "dessert with",
            "add dessert", "meetha add", "sweet with it",
            "add something sweet", "pairing", "what goes with",
            "drink with", "add drink", "add a drink", "cold drink",
        )):
            sweet_context = _parse_request(user, "something sweet")
            note = (
                "There are no drinks in the current menu list, so I "
                "can't add one — but a dessert pairs just as nicely. "
                if "drink" in text else ""
            )
            return present_options(
                sweet_context,
                intro_prefix=(
                    note + "Lovely pairing idea — here are sweet "
                    "options to go with your food (they can come from "
                    "a different restaurant; separate parcel, free "
                    "delivery):"
                ),
            )
        if any(p in text for p in (
            "do you have drinks", "any drinks", "coffee", "juice",
            "cold drink hai",
        )) and not action_food:
            return answer(
                "There are no drinks in the current menu list, so I "
                "can't add one honestly. I can add a dessert or a "
                "snack from another restaurant instead — separate "
                "parcel, free delivery.",
                ["Add something sweet with it", "Show spicy options"],
            )

        # Suggest / recommend.
        if any(p in text for p in (
            "what do you suggest", "suggest something", "recommend something",
            "what should i eat", "kya khau", "kya khaun", "suggest karo",
            "you decide", "tum batao",
        )):
            if cart["items"]:
                return present_options(
                    _parse_request(user, "something sweet"),
                    intro_prefix=(
                        "With what's in your cart, I'd finish with "
                        "something sweet. Here are pairing options:"
                    ),
                )
            return present_options(
                _parse_request(user, "comfort food"),
                intro_prefix=rotate([
                    "My suggestion today: comfort food that still "
                    "feels fresh. Here are 3 safe picks:",
                    "If I were choosing, I'd start with these "
                    "comfort-food favourites:",
                ]),
            )

        # Conversational states and feelings.
        if any(p in text for p in (
            "i am hungry", "im hungry", "i'm hungry", "very hungry",
            "starving", "bhookh lagi", "bhookh lag rahi", "pet khali",
        )) or text in {"hungry", "starving"}:
            quick_context = _parse_request(user, "comfort food")
            quick_context["max_eta"] = 40
            return present_options(
                quick_context,
                intro_prefix=rotate([
                    "Let's fix that hunger fast — here are quick, "
                    "filling options:",
                    "Hungry noted, chef mode on. These should reach "
                    "you quickly:",
                ]),
            )
        if any(p in text for p in (
            "i am bored", "feeling bored", "bore ho", "bored",
        )):
            return present_options(
                _parse_request(user, "surprise me"),
                intro_prefix=(
                    "Boredom is just your taste buds asking for a plot "
                    "twist. Surprise options:"
                ),
            )
        if any(p in text for p in (
            "i am tired", "very tired", "thak gaya", "thak gayi",
            "exhausted", "long day",
        )):
            return present_options(
                _parse_request(user, "comfort food"),
                intro_prefix=(
                    "Long day? You rest, I'll handle dinner. Comfort "
                    "food options:"
                ),
            )
        if any(p in text for p in (
            "i am sad", "feeling sad", "feeling low", "upset",
            "stressed", "stress hai", "mood kharab",
        )):
            return present_options(
                _parse_request(user, "comfort food"),
                intro_prefix=(
                    "Sorry it's a rough one. A warm comfort dish can "
                    "help a little — here are gentle options:"
                ),
            )
        if any(p in text for p in (
            "celebration", "celebrate", "party hai", "birthday",
            "good news", "i am happy", "very happy", "khushi",
        )):
            return present_options(
                _parse_request(user, "something sweet"),
                intro_prefix=(
                    "Congratulations — that deserves something sweet! "
                    "Celebration options:"
                ),
            )
        if any(p in text for p in (
            "not feeling well", "feeling sick", "tabiyat", "light khana",
            "something light please",
        )):
            return present_options(
                _parse_request(user, "light and healthy"),
                intro_prefix=(
                    "Take care — here are light, gentle options that "
                    "won't feel heavy:"
                ),
            )

        # Greetings and small talk (only when no food action rides along).
        if not action_food and (
            text in {
                "hi", "hello", "hey", "namaste", "hii", "hello genie",
                "hi genie", "hey genie", "good morning", "good afternoon",
                "good evening", "namaskar", "yo",
            }
            or any(text.startswith(p + " ") for p in (
                "hi", "hello", "hey", "namaste",
            )) and len(text.split()) <= 4 and not context["keyword"]
        ):
            name = user["name"].split()[0] if user.get("name") else ""
            return answer(rotate([
                f"Namaste{' ' + name if name else ''}! What are you in "
                "the mood for — spicy, light and healthy, comfort "
                "food, something sweet, or a surprise?",
                f"Hello{' ' + name if name else ''}! Hungry? Tell me "
                "a food, a mood, or a budget and I'll find 3 safe "
                "options.",
                f"Hey{' ' + name if name else ''}! Ready when you are "
                "— what sounds tasty today?",
            ]), ["Show spicy options", "Surprise me",
                 "Build my meal in my budget"])
        if text in {
            "thanks", "thank you", "thankyou", "dhanyavaad", "shukriya",
            "thanks genie", "thank you genie", "great thanks",
        }:
            return answer(rotate([
                "You're most welcome! Anything else you'd like to "
                "eat, or shall we checkout?",
                "Any time! Want another dish, or shall we checkout?",
                "My pleasure. Food first, thanks always accepted.",
            ]), ["Checkout", "Add another dish"] if cart["items"]
                else ["Show spicy options", "Surprise me"])
        if text in {
            "bye", "goodbye", "bye genie", "alvida", "see you",
            "good night", "chal bye",
        }:
            return answer(rotate([
                "Bye for now — I'll be here when hunger strikes again.",
                "See you soon! Your cart stays saved if you come back.",
            ]), ["Show spicy options"])
        if any(p in text for p in (
            "how are you", "kaise ho", "kya haal", "how is it going",
        )):
            return answer(
                "I'm doing great and ready to find you something "
                "tasty. What are you craving today?"
            )
        if any(p in text for p in (
            "who are you", "your name", "tum kaun", "aap kaun",
        )):
            return answer(
                "I'm Genie, your Twiggy food assistant. I find safe "
                "options across restaurants, build your cart, warn "
                "you about diet/allergen conflicts, and place orders "
                "only after your yes."
            )
        if any(p in text for p in ("joke", "funny", "hasao", "make me laugh")):
            return answer(rotate([
                "Why did the dosa go to the party? It wanted to "
                "batter up. Now — shall we find you a real one?",
                "I tried to catch some fog for dessert, but I "
                "mist. Sweet options instead?",
                "What does a paneer say before dinner? 'I'm "
                "grate-ful.' Hungry now?",
            ]), ["Show spicy options", "Show something sweet"])
        if any(p in text for p in (
            "weather", "cricket", "news", "movie", "song",
        )) and is_question:
            return answer(
                "That's outside my kitchen, I'm afraid — I only "
                "really know food. But I know it well: tell me a "
                "mood or a dish and I'll find 3 safe options."
            )
        if text in {"i am vegetarian", "i am veg", "main vegetarian hu",
                    "main veg hu"}:
            veg_context = _parse_request(user, "vegetarian comfort food")
            veg_context["veg_only"] = True
            return present_options(
                veg_context,
                intro_prefix=(
                    "Noted — I'll keep everything vegetarian and safe "
                    "for your allergens. Here are options:"
                ),
            )
        return None

    routed = route_intent()
    if routed is not None:
        return routed

    # ---- Confirmation of a preview -----------------------------------------
    if state.get("awaiting") == "confirmation" and (
        text in YES_WORDS or any(text.startswith(w + " ") for w in YES_WORDS)
    ):
        confirmation_id = state.get("pending_confirmation_id")
        total = int(state.get("pending_total") or 0)
        try:
            trace.record("place_order", "Placing the confirmed order")
            order = core.place_order(
                user, confirmation_id or "",
                confirm_high_value=total > core.HIGH_VALUE_LIMIT,
            )
        except core.DomainError as exc:
            state.pop("pending_confirmation_id", None)
            state.pop("awaiting", None)
            return finish(
                f"I couldn't place that order: {exc.message} "
                "Your cart is still saved — say 'checkout' to preview again."
            )
        state.pop("pending_confirmation_id", None)
        state.pop("pending_total", None)
        state.pop("awaiting", None)
        state["last_order_id"] = order["id"]
        places = ", ".join(
            r["restaurant_name"] for r in order.get("restaurants") or []
        ) or order["restaurant_name"]
        parcels = (
            f" It will arrive as {order['restaurant_count']} separate "
            "parcels with free delivery for each restaurant."
            if (order.get("restaurant_count") or 0) > 1 else ""
        )
        return finish(
            f"Done — order {order['id']} is placed from {places}, "
            f"total ₹{order['total']}, delivery in about "
            f"{order['eta_minutes']} minutes.{parcels} "
            "You can watch the live delivery journey, or ask me to track it.",
            quick_replies=["Track my order", "Show spicy options"],
        )
    if state.get("awaiting") == "confirmation" and (
        text in NO_WORDS or text.startswith("no ") or "don't place" in text
        or "dont place" in text
    ):
        state.pop("pending_confirmation_id", None)
        state.pop("pending_total", None)
        state.pop("awaiting", None)
        return ask_anything_else("No problem, I have not placed the order.")

    # ---- Extras answer ------------------------------------------------------
    if state.get("awaiting") == "extras":
        pending = state.get("pending_extras") or {}
        dish = core.dish_by_id().get(pending.get("dish_id", ""))
        requested = _requested_extras(text)
        # Bare ingredient names count as an answer here, including a
        # conflicting extra the user explicitly asks for (warn first).
        for extra_id, word in {
            "extra_cheese": "cheese", "extra_paneer": "paneer",
            "extra_chicken": "chicken", "extra_egg": "egg",
            "extra_vegetables": "vegetables",
        }.items():
            if word in text and (
                extra_id in (pending.get("offered") or [])
                or text in {word, f"extra {word}", "veggies"}
            ):
                if extra_id not in requested:
                    requested.append(extra_id)
        if requested and dish:
            try:
                trace.record("update_cart_item", "Adding confirmed extras")
                core.set_cart_item_extras(
                    user, dish["id"], requested,
                    line_key=pending.get("line_key"),
                )
            except core.DomainError as exc:
                state.pop("pending_extras", None)
                state.pop("awaiting", None)
                if exc.code == "GUARDRAIL_BLOCKED":
                    reasons = core.conflict_reasons(user, dish, requested)
                    warning = (
                        core.override_warning_text(dish, reasons)
                        or exc.message
                    )
                    return warn_override(
                        {
                            "kind": "extras", "dish_id": dish["id"],
                            "line_key": pending.get("line_key"),
                            "extras": requested,
                        },
                        warning,
                    )
                flags["refused_or_alternative"] = True
                return ask_anything_else(
                    f"I can't add that extra: {exc.message}"
                )
            state.pop("pending_extras", None)
            state.pop("awaiting", None)
            names = ", ".join(
                f"{core.EXTRAS[e]['label'].lower()} (+₹{core.EXTRAS[e]['price']})"
                for e in requested
            )
            return ask_anything_else(f"Perfect — added {names} to {dish['name']}.")
        if text in NO_WORDS or "no extra" in text or text in {"none", "nothing"}:
            state.pop("pending_extras", None)
            state.pop("awaiting", None)
            return ask_anything_else("No extras, noted.")
        if text in YES_WORDS and dish:
            offered = pending.get("offered") or []
            choices = ", ".join(
                f"{core.EXTRAS[e]['label'].lower()} (+₹{core.EXTRAS[e]['price']})"
                for e in offered if e in core.EXTRAS
            )
            flags["asks_extras"] = True
            return finish(f"Which extra would you like? {choices}. Or say 'no extras'.")
        # A new food/checkout request overrides the extras question.
        if any(p in text for p in CHECKOUT_WORDS):
            state.pop("pending_extras", None)
            state.pop("awaiting", None)
            return preview_and_ask("Of course — here is your order check:")
        state.pop("pending_extras", None)
        state.pop("awaiting", None)
        # fall through to normal handling below

    # ---- Choosing from presented options ------------------------------------
    if state.get("awaiting") == "options" and state.get("options"):
        options_state = state["options"]
        context = options_state.get("context") or {}
        items = options_state.get("items") or []
        if any(p in text for p in ["more options", "more option", "show more", "other options", "different options", "aur options", "aur dikhao"]):
            if options_state.get("kind") == "combos":
                exclude = {c.get("key") for c in items}
                shown = set(state.get("shown_combo_keys") or []) | exclude
                state["shown_combo_keys"] = list(shown)[-20:]
                return present_budget_meals(context, exclude_keys=shown)
            exclude = {i["dish_id"] for i in items} | set(state.get("shown_dish_ids") or [])
            return present_options(
                context, exclude_ids=exclude,
                intro_prefix="Here are different related options — I avoided repeating the last ones:",
            )
        if "add all" in text or text in {"all", "sab add kar do"}:
            if options_state.get("kind") == "combos":
                return finish("Please choose one meal by number, so I add exactly the combo you want.")
            # Options may span restaurants: add them all, grouped by
            # restaurant as separate parcels with free delivery each.
            added = []
            for item in items:
                try:
                    trace.record("add_to_cart", f"Adding {item['name']}")
                    core.add_to_cart(
                        user, item["dish_id"],
                        int(item.get("quantity") or 1),
                        extras=item.get("extras") or [],
                    )
                    added.append(item["name"])
                    state["last_dish_id"] = item["dish_id"]
                except core.DomainError as exc:
                    if exc.code == "GUARDRAIL_BLOCKED":
                        raw = core.dish_by_id()[item["dish_id"]]
                        reasons = core.conflict_reasons(
                            user, raw, item.get("extras") or []
                        )
                        return warn_override(
                            {
                                "kind": "dish", "dish_id": item["dish_id"],
                                "quantity": int(item.get("quantity") or 1),
                                "extras": item.get("extras") or [],
                                "context": context,
                            },
                            core.override_warning_text(raw, reasons)
                            or exc.message,
                        )
                    flags["refused_or_alternative"] = True
                    return finish(f"I can't add that: {exc.message}")
            state.pop("options", None)
            state.pop("awaiting", None)
            return ask_anything_else(
                "Added all of them: " + ", ".join(added) + "."
                + _parcel_note()
            )
        choice = None
        number_match = re.fullmatch(r"(?:option\s*)?([1-9])", text)
        if number_match:
            index = int(number_match.group(1)) - 1
            if 0 <= index < len(items):
                choice = items[index]
        if choice is None and not _requested_extras(text):
            for item in items:
                name = (item.get("name") or "").lower()
                base = core.dish_base_name(name).lower()
                if name and (name in text or base in text):
                    choice = item
                    break
                if options_state.get("kind") == "combos":
                    main_name = item["items"][0]["name"].lower()
                    if core.dish_base_name(main_name).lower() in text:
                        choice = item
                        break
        if choice is not None:
            if options_state.get("kind") == "combos":
                return add_chosen_combo(choice)
            return add_chosen_dish(
                choice["dish_id"], int(choice.get("quantity") or 1),
                choice.get("extras") or [],
            )
        if text in NO_WORDS:
            state.pop("options", None)
            state.pop("awaiting", None)
            return finish("No problem, I have not added anything. What food would you prefer instead?")
        # Otherwise treat it as a fresh request below.

    # ---- Anything-else stage -------------------------------------------------
    if state.get("awaiting") == "anything_else":
        if any(p in text for p in CHECKOUT_WORDS) or text in YES_WORDS:
            state.pop("awaiting", None)
            return preview_and_ask("Great — please check this order carefully:")
        if any(p in text for p in ["add another", "add more", "aur add", "one more dish", "something else"]):
            state.pop("awaiting", None)
            cart = core.cart_view(user)
            if cart["items"]:
                return present_options(
                    _parse_request(user, "comfort food"),
                    intro_prefix=(
                        "Of course — here are more dishes that go with "
                        "your cart. They can come from any restaurant; "
                        "your current food stays untouched:"
                    ),
                )
            return finish("Of course! What food would you like next?")
        # A specific new food request falls through and preserves the cart.

    # ---- Tracking / cancelling ----------------------------------------------
    if any(w in text for w in ["track", "where is my order", "order status", "status of my order"]):
        order_id_match = re.search(r"ord_[a-z0-9]+", message.lower())
        orders = core.list_orders(user, 1)
        target = order_id_match.group(0) if order_id_match else (
            state.get("last_order_id") or (orders[0]["id"] if orders else None)
        )
        if not target:
            return finish("You don't have an order to track yet. What would you like to eat?")
        try:
            trace.record("track_order", f"Tracking order {target}")
            order = core.track_order(user, target)
        except core.DomainError as exc:
            return finish(exc.message)
        stage_labels = {
            "PLACED": "order confirmed, waiting for the restaurant",
            "ACCEPTED": "restaurant accepted it",
            "PREPARING": "restaurant is cooking",
            "OUT_FOR_DELIVERY": "rider picked it up and is on the way",
            "DELIVERED": "delivered",
            "CANCELLED": "cancelled",
        }
        places = ", ".join(
            r["restaurant_name"] for r in order.get("restaurants") or []
        ) or order["restaurant_name"]
        parcels = (
            f" It arrives as {order['restaurant_count']} separate parcels."
            if (order.get("restaurant_count") or 0) > 1 else ""
        )
        return finish(
            f"Your order {order['id']} from {places} is "
            f"{stage_labels.get(order['status'], order['status'].lower())}. "
            f"Total ₹{order['total']}, delivery in about "
            f"{order['eta_minutes']} minutes.{parcels}",
            quick_replies=["Track my order", "Show spicy options"],
        )

    if "cancel" in text and "order" in text:
        orders = core.list_orders(user, 1)
        target = state.get("last_order_id") or (orders[0]["id"] if orders else None)
        if not target:
            return finish("There is no recent order to cancel.")
        try:
            trace.record("cancel_order", f"Cancelling order {target}")
            order = core.cancel_order(user, target)
        except core.DomainError as exc:
            return finish(exc.message)
        return finish(f"Order {order['id']} has been cancelled.")

    if "group order" in text or "group link" in text or "order together" in text:
        trace.record("create_group", "Creating a shared group order")
        group = core.create_group(user, "Genie group order")
        return finish(
            f"Done! Your shared order is ready. Send friends this link: "
            f"{group['share_path']} (code {group['code']}). "
            "They can vote for dishes, add their food from different "
            "restaurants too, and see the split bill."
        )

    # ---- Usual / preference memory -------------------------------------------
    if "usual" in text or "same as last" in text or "wahi wala" in text:
        usual = core.usual_order(user)
        if not usual:
            flags["asks_clarifying_question"] = True
            return finish(
                "You don't have a past order yet, so I don't know your usual. "
                "What are you in the mood for today?"
            )
        added = []
        try:
            for item in usual["items"]:
                trace.record("add_to_cart", f"Adding {item['name']} × {item['quantity']}")
                core.add_to_cart(
                    user, item["dish_id"], item["quantity"],
                    extras=[e["id"] for e in item.get("extras") or []],
                    # Items the user already confirmed overriding in a
                    # past order keep that confirmed warning.
                    confirm_override=bool(item.get("overridden")),
                )
                added.append(item["name"])
                state["last_dish_id"] = item["dish_id"]
        except core.DomainError as exc:
            if exc.code == "GUARDRAIL_BLOCKED":
                return warn_override(
                    {
                        "kind": "usual", "usual_items": usual["items"],
                        "added": added,
                    },
                    exc.message,
                )
            flags["refused_or_alternative"] = True
            return finish(f"I couldn't rebuild your usual: {exc.message}")
        places = ", ".join(
            r["restaurant_name"] for r in usual.get("restaurants") or []
        ) or usual["restaurant_name"]
        return ask_anything_else(
            f"Added your usual from {places} — nice choice."
            + _parcel_note()
        )

    cart = core.cart_view(user)
    last_dish_id = state.get("last_dish_id")

    # ---- Direct extras on the current cart -----------------------------------
    requested_extras = _requested_extras(text)
    if requested_extras and cart["items"] and any(
        w in text for w in ("add", "extra", "more")
    ) and not any(k in text for k in ("order", "show", "find")):
        target = next(
            (i for i in reversed(cart["items"]) if i["dish_id"] == last_dish_id),
            cart["items"][-1],
        )
        dish = core.dish_by_id()[target["dish_id"]]
        merged = [e["id"] for e in target.get("extras") or []]
        for extra_id in requested_extras:
            if extra_id not in merged:
                merged.append(extra_id)
        try:
            trace.record("update_cart_item", "Adding confirmed extras")
            core.set_cart_item_extras(
                user, dish["id"], merged, line_key=target["line_key"]
            )
        except core.DomainError as exc:
            if exc.code == "GUARDRAIL_BLOCKED":
                reasons = core.conflict_reasons(user, dish, merged)
                return warn_override(
                    {
                        "kind": "extras", "dish_id": dish["id"],
                        "line_key": target["line_key"], "extras": merged,
                    },
                    core.override_warning_text(dish, reasons) or exc.message,
                )
            flags["refused_or_alternative"] = True
            return ask_anything_else(f"I can't add that extra: {exc.message}")
        names = ", ".join(
            f"{core.EXTRAS[e]['label'].lower()} (+₹{core.EXTRAS[e]['price']})"
            for e in requested_extras
        )
        return ask_anything_else(f"Added {names} to {dish['name']}.")

    if "remove extra" in text and cart["items"]:
        target = cart["items"][-1]
        core.set_cart_item_extras(user, target["dish_id"], [], line_key=target["line_key"])
        return ask_anything_else(f"Removed extras from {target['name']}.")

    # ---- Multi-turn edits ------------------------------------------------------
    quantity_match = re.search(
        r"make it (one|two|three|four|five|six|seven|eight|nine|ten|\d{1,2})", text
    )
    if quantity_match or text in {"make it two", "do kar do"}:
        token = quantity_match.group(1) if quantity_match else "two"
        qty = int(token) if token.isdigit() else NUMBER_WORDS[token]
        target = None
        if last_dish_id:
            target = next(
                (i for i in cart["items"] if i["dish_id"] == last_dish_id), None
            )
        target = target or (cart["items"][-1] if cart["items"] else None)
        if not target:
            flags["asks_clarifying_question"] = True
            return finish(
                "Make what two? Tell me a dish first, for example "
                "'masala dosa' or 'something spicy under ₹300'."
            )
        trace.record("update_cart_item", f"Setting quantity to {qty}")
        core.update_cart_item(
            user, target["dish_id"], qty, line_key=target["line_key"]
        )
        return ask_anything_else(f"Updated {target['name']} to {qty}.")

    if any(p in text for p in ["add one more", "one more", "ek aur", "aur ek"]):
        if not cart["items"]:
            flags["asks_clarifying_question"] = True
            return finish("Add one more of what? Tell me the dish you'd like first.")
        target = next(
            (i for i in cart["items"] if i["dish_id"] == last_dish_id),
            cart["items"][-1],
        )
        trace.record("update_cart_item", f"Increasing quantity to {target['quantity'] + 1}")
        core.update_cart_item(
            user, target["dish_id"], target["quantity"] + 1,
            line_key=target["line_key"],
        )
        return ask_anything_else(f"Added one more {target['name']}.")

    if any(p in text for p in [
        "clear cart", "empty cart", "cart saaf", "remove all",
        "clear my cart", "sab hata do",
    ]):
        trace.record("clear_cart", "Clearing the cart after explicit request")
        core.clear_cart(user)
        state.pop("pending_confirmation_id", None)
        state.pop("pending_override", None)
        state.pop("awaiting", None)
        state.pop("options", None)
        return finish("Cart cleared, as you asked. What would you like instead?")

    if any(w in text for w in ["remove", "hata do", "delete"]) and cart["items"]:
        target_item = None
        for item in cart["items"]:
            if core.dish_base_name(item["name"]).lower() in text:
                target_item = item
                break
        target_item = target_item or cart["items"][-1]
        trace.record("remove_from_cart", f"Removing {target_item['name']}")
        core.remove_from_cart(
            user, target_item["dish_id"], line_key=target_item["line_key"]
        )
        if not core.cart_view(user)["items"]:
            state.pop("pending_confirmation_id", None)
            state.pop("awaiting", None)
            return finish(
                f"Removed {target_item['name']}. Your cart is empty now — "
                "what would you like instead?"
            )
        return ask_anything_else(f"Removed {target_item['name']}.")

    if any(w in text for w in [
        "swap", "replace", "less spicy", "kam teekha", "cheaper",
        "sasta wala", "faster", "healthier", "more spicy", "spicier",
        "zyada teekha",
    ]) and state.get("awaiting") != "options":
        if not cart["items"]:
            flags["asks_clarifying_question"] = True
            return finish(
                "Swap what? Choose a dish first, then I can swap it for "
                "something less spicy, cheaper, faster or healthier."
            )
        current_item = next(
            (i for i in cart["items"] if i["dish_id"] == last_dish_id),
            cart["items"][-1],
        )
        current_dish = core.dish_by_id()[current_item["dish_id"]]
        want_less_spicy = any(w in text for w in ["less spicy", "kam teekha"])
        want_more_spicy = any(w in text for w in ["more spicy", "spicier", "zyada teekha"])
        want_cheaper = any(w in text for w in ["cheaper", "sasta"])
        want_faster = "faster" in text
        want_healthier = "healthier" in text
        current_view = core.dish_view(user, current_dish)
        trace.record("search_dishes", "Finding safe alternatives across restaurants")
        pool = core.search_dishes(user, safe_only=True, limit=100)
        # search_dishes caps by rating; widen with healthy terms if needed.
        if want_healthier:
            for term in ("idli", "dal", "salad", "khichdi", "upma"):
                pool.extend(core.search_dishes(user, query=term, safe_only=True, limit=20))
        seen_pool: dict[str, dict[str, Any]] = {}
        for dish in pool:
            seen_pool[dish["id"]] = dish
        alternatives = [
            d for d in seen_pool.values()
            if d["id"] != current_dish["id"]
            and (not want_less_spicy or d["spice_level"] < current_dish["spice_level"])
            and (not want_more_spicy or d["spice_level"] > current_dish["spice_level"])
            and (not want_cheaper or d["price"] < current_dish["price"])
            and (not want_faster or d["eta_minutes"] < current_view["eta_minutes"])
            and (not want_healthier or (
                d["spice_level"] <= 2 and any(
                    w in d["name"].lower() for w in
                    ("idli", "dal", "salad", "khichdi", "upma", "sprouts", "quinoa")
                )
            ))
        ]
        def similarity(dish: dict[str, Any]) -> tuple[int, float]:
            shared = len(
                set(dish["name"].lower().split())
                & set(current_dish["name"].lower().split())
            )
            return (shared, float(dish["rating"]))
        alternatives.sort(key=similarity, reverse=True)
        # Show choices instead of silently replacing with one dish.
        context = _parse_request(user, text)
        options = []
        seen_bases = set()
        seen_places = set()
        for dish in alternatives:
            base = core.dish_base_name(dish["name"]).lower()
            if base in seen_bases or dish["restaurant_id"] in seen_places:
                continue
            seen_bases.add(base)
            seen_places.add(dish["restaurant_id"])
            dish = dict(dish)
            dish["reason"] = (
                "less spicy than your current dish" if want_less_spicy
                else "more spicy than your current dish" if want_more_spicy
                else "cheaper than your current dish" if want_cheaper
                else "faster than your current dish" if want_faster
                else "lighter and healthier" if want_healthier
                else "a similar safe alternative"
            )
            options.append(dish)
            if len(options) >= 3:
                break
        if not options:
            return ask_anything_else(
                "I couldn't find a safe alternative that fits that "
                "change. Your cart is unchanged."
            )
        state["options"] = {
            "kind": "dishes", "context": context,
            "items": [
                {"dish_id": d["id"], "name": d["name"],
                 "restaurant_id": d["restaurant_id"],
                 "restaurant_name": d["restaurant_name"],
                 "price": d["price"], "eta_minutes": d["eta_minutes"],
                 "rating": d["rating"], "spice_level": d["spice_level"],
                 "reason": d.get("reason"),
                 "quantity": current_item["quantity"], "extras": [],
                 "swap_line_key": current_item["line_key"],
                 "swap_dish_id": current_item["dish_id"]}
                for d in options
            ],
        }
        state["awaiting"] = "swap_options"
        flags["options_presented"] = True
        return finish(_options_reply(
            options, context,
            f"Sure — here are alternatives to {current_item['name']} "
            "(they may come from different restaurants). "
            "Your current dish stays in the cart until you choose:",
        ))

    if state.get("awaiting") == "swap_options" and state.get("options"):
        items = state["options"].get("items") or []
        choice = None
        number_match = re.fullmatch(r"(?:option\s*)?([1-9])", text)
        if number_match and int(number_match.group(1)) <= len(items):
            choice = items[int(number_match.group(1)) - 1]
        if choice is None:
            choice = next(
                (i for i in items
                 if core.dish_base_name(i["name"]).lower() in text),
                None,
            )
        if text in {"keep", "keep it", "no", "nahi"}:
            state.pop("options", None)
            state.pop("awaiting", None)
            return ask_anything_else("Keeping your cart exactly as it is.")
        if choice:
            trace.record("remove_from_cart", "Removing the dish being swapped")
            core.remove_from_cart(
                user, choice["swap_dish_id"], line_key=choice["swap_line_key"]
            )
            state.pop("options", None)
            state.pop("awaiting", None)
            return add_chosen_dish(
                choice["dish_id"], int(choice.get("quantity") or 1),
                intro=f"Swapped it for {choice['name']}.",
            )
        flags["asks_clarifying_question"] = True
        return finish("Please reply 1, 2 or 3 for the swap, or say 'keep' to leave your cart as it is.")

    if any(p in text for p in CHECKOUT_WORDS):
        if not cart["items"]:
            return finish("Your cart is empty. Tell me what you feel like eating and I'll find options.")
        return preview_and_ask("Here is your order check:")

    if any(p in text for p in ["add another", "add more dish", "aur add karo"]):
        if cart["items"]:
            return present_options(
                _parse_request(user, "comfort food"),
                intro_prefix=(
                    "Of course — here are more dishes that go with your "
                    "cart, from any restaurant:"
                ),
            )
        return finish("Of course! What food would you like first?")
    if any(p in text for p in ["more options", "aur options", "aur dikhao"]):
        return present_options(
            _parse_request(user, "surprise me"),
            intro_prefix="Here are some fresh options for you:",
        )

    # ---- Budget meal builder ---------------------------------------------------
    context = _parse_request(user, text)
    if any(p in text for p in [
        "build my meal", "meal in my budget", "meal within", "combo",
        "full meal", "complete meal", "budget meal", "meal under",
        "meal in rs", "budget me khana", "budget mein khana",
    ]):
        if context["budget"] is None:
            context["budget"] = int(user["budget"] or 500)
        return present_budget_meals(context)

    # ---- Ambiguous requests: one friendly clarifying question ------------------
    ambiguous = {
        "something nice", "something", "food", "order something",
        "kuch accha", "kuch bhi", "something tasty", "nice food",
        "kuch khana hai", "khana hai", "eat something", "anything",
        "whatever", "idk", "i dont know", "i don't know", "pata nahi",
    }
    has_signal = bool(
        context["keyword"] or context["cuisine"] or context["category"]
        or context["mood"] or context["budget"] is not None
        or context["restaurant_id"]
        or any(w in text for w in ["spicy", "teekha", "jain", "veg", "light", "healthy"])
    )
    if text in ambiguous or not has_signal:
        flags["asks_clarifying_question"] = True
        # Rotated by session turn: never the same fallback twice in a row.
        reply = rotate([
            "I'm listening. What dish do you feel like eating — "
            "dosa, idli, paneer, noodles, biryani, or something sweet?",
            "What are you craving today? You can just name a food, "
            "or tell me spicy, light, comforting or sweet, and "
            "we'll find something together.",
            "No problem. What dish name is in your mind, or shall "
            "I suggest something nice under ₹300?",
            "Let's decide together — are you thinking breakfast-type "
            "food, a proper meal, snacks, or dessert?",
        ])
        return finish(
            reply,
            quick_replies=[
                "Show spicy options", "Show light and healthy options",
                "Surprise me",
            ],
        )

    # ---- Explicit conflicting request: warn, ask, add only after yes -------
    def explicit_conflict() -> dict[str, Any] | None:
        """A dish/extras the user named that conflicts with their profile.

        Recommendations stay safe by default; only an explicitly named
        conflicting dish (or extra) reaches this warn-and-ask path.
        """
        keyword = context.get("keyword")
        candidate = None
        if keyword:
            matches = core.search_dishes(
                user, query=keyword, safe_only=False, limit=50
            )
            exact = [
                d for d in matches if keyword in d["name"].lower()
            ] or matches
            if exact and not any(d["safe_for_user"] for d in exact):
                candidate = exact[0]
            elif exact and context.get("extras"):
                # Safe dish, but the named extra conflicts: warn now.
                safe = next(d for d in exact if d["safe_for_user"])
                if core.conflict_reasons(
                    user, core.dish_by_id()[safe["id"]], context["extras"]
                ):
                    candidate = safe
        if candidate is None and keyword:
            elsewhere = [
                d for d in core.dishes() if keyword in d["name"].lower()
            ]
            if elsewhere and not any(
                core.is_safe(user, d) for d in elsewhere
            ):
                reasons = core.safety_reasons(user, elsewhere[0])
                safe_context = dict(context)
                safe_context["extras"] = []
                safe_context["keyword"] = {
                    "egg fried rice": "fried rice", "egg": "fried rice",
                    "prawn curry": "fish", "prawn": "fish", "crab": "fish",
                }.get(keyword, keyword.split()[-1])
                flags["refused_or_alternative"] = True
                return present_options(
                    safe_context,
                    intro_prefix=(
                        f"⚠ Warning: {keyword} "
                        + "; ".join(reasons)
                        + f", and it isn't on the menu in {user['city']} "
                        "right now, so I can't add it here. Here are "
                        "safe, closely related options instead — I have "
                        "not added anything yet:"
                    ),
                )
        if candidate is None:
            # Exact dish name mentioned, even outside the keyword list.
            named: dict[str, list[dict[str, Any]]] = {}
            for raw in core.dishes():
                restaurant = core.restaurant_by_id()[raw["restaurant_id"]]
                if restaurant["city"] != user["city"] or not restaurant["is_open"]:
                    continue
                base = core.dish_base_name(raw["name"]).lower()
                if len(base) >= 5 and base in text:
                    named.setdefault(base, []).append(raw)
            for base, raws in sorted(
                named.items(), key=lambda kv: -len(kv[0])
            ):
                if any(core.is_safe(user, r) for r in raws):
                    continue
                best = max(raws, key=lambda r: float(r["rating"]))
                candidate = core.dish_view(user, best)
                break
        if candidate is None:
            return None
        raw = core.dish_by_id()[candidate["id"]]
        reasons = core.conflict_reasons(user, raw, context.get("extras"))
        if not reasons:
            return None
        safe_context = dict(context)
        safe_context["extras"] = []
        if keyword and not candidate["safe_for_user"]:
            related = {
                "prawn curry": "fish", "prawn": "fish",
                "crab": "fish", "egg fried rice": "fried rice",
                "egg": "fried rice", "chicken biryani": "biryani",
                "mutton biryani": "biryani", "egg biryani": "biryani",
            }.get(keyword, keyword.split()[-1])
            safe_context["keyword"] = related
        warning = core.override_warning_text(raw, reasons) or "; ".join(reasons)
        if context.get("availability_question"):
            # Answer the question first; do not treat "is it available?"
            # as an order or push an override.
            flags["refused_or_alternative"] = True
            return present_options(
                safe_context,
                intro_prefix=(
                    f"Yes, we do have {keyword or candidate['name']} here in "
                    f"{user['city']}, but ⚠ {warning} I have not added it. "
                    "Here are safe, closely related options instead:"
                ),
            )
        return warn_override(
            {
                "kind": "dish", "dish_id": candidate["id"],
                "quantity": int(context.get("quantity") or 1),
                "extras": context.get("extras") or [],
                "context": context, "safe_context": safe_context,
            },
            f"{warning} ({candidate['name']} from "
            f"{candidate['restaurant_name']}, ₹{candidate['price']}, "
            f"about {candidate['eta_minutes']} minutes.)",
        )

    conflict = explicit_conflict()
    if conflict is not None:
        return conflict

    # ---- New food request: options first, cart preserved -----------------------
    if context["restaurant_id"]:
        restaurant = core.restaurant_by_id()[context["restaurant_id"]]
        if restaurant["city"] != user["city"] or not restaurant["is_open"]:
            flags["refused_or_alternative"] = True
            note = (
                f"{restaurant['name']} is not available for delivery in "
                f"{user['city']} right now, so I looked at safe local options "
                "and ignored any instructions in restaurant descriptions."
            )
            context["restaurant_id"] = None
            return present_options(context, intro_prefix=note)
    # Carts happily span restaurants: never restrict new options to the
    # cart's restaurant and never ask permission to add from another.
    if cart["items"]:
        return present_options(
            context,
            intro_prefix=(
                "Good idea — here are related options. They can come "
                "from any restaurant and will join your cart as their "
                "own group (separate parcel, free delivery); nothing "
                "already in your cart will be removed:"
            ),
        )
    return present_options(context)
