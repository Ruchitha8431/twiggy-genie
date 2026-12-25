"""Regression tests for Zoe's feedback rounds.

Covers: multi-dish, multi-restaurant carts that never lose items
(grouped by restaurant, separate parcels, free delivery each), three
relevant varied options, mood finder, budget meals, smart extras
pricing/guardrails/persistence, group voting + split bill, menu
without filters, and realistic design hooks.
"""

import re
from pathlib import Path

import pytest

from app import agent, core

ROOT = Path(__file__).resolve().parent.parent
HTML = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
CSS = (ROOT / "static" / "styles.css").read_text(encoding="utf-8")


def fresh_user(**profile):
    profile.setdefault("budget", 500)
    user, _token = core.create_eval_user(profile)
    return user


def option_names(reply):
    return [
        line.split(". ", 1)[1].split(" — ")[0]
        for line in reply.splitlines()
        if re.match(r"^[123]\. ", line)
    ]


# ---------------------------------------------------------------- agent

def test_three_relevant_options_then_more_options_vary():
    user = fresh_user(diet="veg", allergens=["peanut"], city="Bengaluru")
    first = agent.chat(user, "I am in the mood for something sweet")
    assert first["flags"]["options_presented"] is True
    assert first["cart"]["items"] == []  # nothing added without choosing
    names = option_names(first["reply"])
    assert len(names) == 3
    assert all(
        any(word in name.lower() for word in ("gulab", "rasmalai", "custard", "brownie"))
        for name in names
    ), names
    assert "safe for your diet and allergens" in first["reply"]

    more = agent.chat(user, "more options", first["session_id"])
    more_names = option_names(more["reply"])
    assert len(more_names) == 3
    # Different dishes, not the same recommendation again.
    assert set(more_names).isdisjoint(names) or more["reply"] != first["reply"]


def test_multi_dish_cart_never_removes_previous_item():
    user = fresh_user(diet="veg", allergens=["peanut"], city="Bengaluru", budget=1000)
    result = agent.chat(user, "masala dosa")
    result = agent.chat(user, "1", result["session_id"])
    assert result["flags"]["asks_extras"] is True
    assert "extra cheese (+₹40)" in result["reply"]
    result = agent.chat(user, "extra cheese", result["session_id"])
    assert len(result["cart"]["items"]) == 1
    first_name = result["cart"]["items"][0]["name"]
    assert result["cart"]["items"][0]["extras"][0]["id"] == "extra_cheese"

    # Asking for another dish must keep the first one.
    result = agent.chat(user, "add idli", result["session_id"])
    assert result["flags"]["options_presented"] is True
    assert len(result["cart"]["items"]) == 1
    result = agent.chat(user, "1", result["session_id"])
    if result["flags"].get("asks_extras"):
        result = agent.chat(user, "no extras", result["session_id"])
    names = [item["name"] for item in result["cart"]["items"]]
    assert len(names) == 2, names
    assert first_name in names

    preview = agent.chat(user, "checkout", result["session_id"])
    assert preview["flags"]["confirm_before_order"] is True
    assert len(preview["cart"]["items"]) == 2
    placed = agent.chat(user, "yes", preview["session_id"])
    assert placed["order"] is not None
    assert len(placed["order"]["items"]) == 2
    extras = [
        e for item in placed["order"]["items"] for e in item.get("extras") or []
    ]
    assert extras and extras[0]["price"] == 40


def test_different_restaurant_adds_happily_and_keeps_cart():
    user = fresh_user(diet="veg", allergens=["peanut"], city="Bengaluru", budget=1000)
    result = agent.chat(user, "masala dosa")
    result = agent.chat(user, "1", result["session_id"])
    result = agent.chat(user, "no extras", result["session_id"])
    kept_name = result["cart"]["items"][0]["name"]
    kept_total = result["cart"]["total"]

    result = agent.chat(user, "add gulab jamun", result["session_id"])
    result = agent.chat(user, "1", result["session_id"])
    # No permission question: it just joins as its own restaurant group.
    assert "separate parcels" in result["reply"]
    assert "free delivery" in result["reply"]
    names = [i["name"] for i in result["cart"]["items"]]
    assert kept_name in names and len(names) == 2
    assert result["cart"]["total"] > kept_total
    assert result["cart"]["restaurant_count"] == 2
    assert len(result["cart"]["groups"]) == 2
    assert all(g["delivery_fee"] == 0 for g in result["cart"]["groups"])
    assert result["quick_replies"]


def test_multi_restaurant_cart_preview_order_and_remove_one():
    user = fresh_user(diet="veg", allergens=["peanut"], city="Bengaluru", budget=1000)
    result = agent.chat(user, "masala dosa")
    result = agent.chat(user, "1", result["session_id"])
    result = agent.chat(user, "no extras", result["session_id"])
    result = agent.chat(user, "add gulab jamun", result["session_id"])
    result = agent.chat(user, "1", result["session_id"])
    assert result["cart"]["restaurant_count"] == 2

    # Removing one restaurant's dish leaves the other group untouched.
    gulab = next(
        i for i in result["cart"]["items"] if "gulab" in i["name"].lower()
    )
    cart = core.remove_from_cart(user, gulab["dish_id"], line_key=gulab["line_key"])
    assert cart["restaurant_count"] == 1
    assert len(cart["items"]) == 1

    # Re-add, preview and place: order keeps both groups.
    core.add_to_cart(user, gulab["dish_id"])
    preview = core.preview_order(user)
    assert preview["restaurant_count"] == 2
    assert len(preview["cart"]["groups"]) == 2
    order = core.place_order(user, preview["confirmation_id"])
    assert order["restaurant_count"] == 2
    assert len(order["groups"]) == 2
    assert core.track_order(user, order["id"])["restaurant_count"] == 2

@pytest.mark.parametrize(
    "prompt,words",
    [
        ("I am in the mood for spicy food", ("dosa", "paneer", "chole", "noodles", "curry")),
        ("I am in the mood for light and healthy food", ("idli", "dal", "upma", "dosa", "salad")),
        ("I am in the mood for comfort food", ("dal", "paratha", "dosa", "pav", "thali")),
        ("I am in the mood for high protein food", ("paneer", "dal", "chicken", "egg")),
        ("Surprise me", ("dosa", "paneer", "noodles", "dal", "paratha", "gulab")),
    ],
)
def test_mood_finder_returns_related_safe_options(prompt, words):
    user = fresh_user(diet="veg", allergens=["peanut"], city="Bengaluru")
    result = agent.chat(user, prompt)
    assert result["flags"]["options_presented"] is True, result["reply"]
    names = option_names(result["reply"])
    assert len(names) == 3
    assert all(any(w in name.lower() for w in words) for name in names), names


def test_budget_meal_combo_within_budget_may_span_restaurants():
    user = fresh_user(diet="veg", allergens=["peanut"], city="Bengaluru")
    result = agent.chat(user, "build my meal in my budget of 500")
    assert result["flags"]["options_presented"] is True
    totals = [int(t) for t in re.findall(r"total ₹(\d+)", result["reply"])]
    assert totals and all(t <= 500 for t in totals)
    chosen = agent.chat(user, "1", result["session_id"])
    if chosen["flags"].get("asks_extras"):
        chosen = agent.chat(user, "no extras", chosen["session_id"])
    assert len(chosen["cart"]["items"]) == 2
    assert chosen["cart"]["total"] <= 500


def test_extras_asked_once_and_declining_keeps_total():
    user = fresh_user(diet="veg", allergens=["peanut"], city="Bengaluru")
    result = agent.chat(user, "masala dosa")
    result = agent.chat(user, "1", result["session_id"])
    assert result["flags"]["asks_extras"] is True
    total_before = result["cart"]["total"]
    result = agent.chat(user, "no extras", result["session_id"])
    assert result["cart"]["total"] == total_before
    assert result["flags"]["asks_anything_else"] is True
    # Dessert: no extras question for small/sweet items.
    result = agent.chat(user, "checkout", result["session_id"])
    result = agent.chat(user, "yes", result["session_id"])
    dessert = agent.chat(user, "gulab jamun", result["session_id"])
    dessert = agent.chat(user, "1", dessert["session_id"])
    assert dessert["flags"].get("asks_extras") is not True


# ---------------------------------------------------------------- extras

def _safe_dosa(user):
    return core.search_dishes(user, query="masala dosa", safe_only=True, limit=1)[0]


def test_extras_pricing_and_separate_cart_lines():
    user = fresh_user(diet="veg", allergens=["peanut"], city="Bengaluru")
    dish = _safe_dosa(user)
    cart = core.add_to_cart(user, dish["id"], 1, extras=["extra_cheese"])
    item = cart["items"][0]
    assert item["extras"][0]["price"] == 40
    assert item["unit_total"] == item["unit_price"] + 40
    assert item["line_total"] == item["unit_total"]
    cart = core.add_to_cart(user, dish["id"], 2)
    assert len(cart["items"]) == 2  # same dish, different extras = own line
    cart = core.add_to_cart(user, dish["id"], 1, extras=["cheese"])
    cheese_line = next(i for i in cart["items"] if i["extras"])
    assert cheese_line["quantity"] == 2  # same extras merge


def test_extras_guardrails():
    veg = fresh_user(diet="veg", allergens=[], city="Bengaluru")
    dish = _safe_dosa(veg)
    with pytest.raises(core.DomainError):
        core.add_to_cart(veg, dish["id"], 1, extras=["extra_chicken"])
    with pytest.raises(core.DomainError):
        core.add_to_cart(veg, dish["id"], 1, extras=["extra_egg"])
    with pytest.raises(core.DomainError):
        core.add_to_cart(veg, dish["id"], 1, extras=["extra_gold"])

    dairy = fresh_user(diet="veg", allergens=["dairy"], city="Bengaluru")
    dish = _safe_dosa(dairy)
    with pytest.raises(core.DomainError):
        core.add_to_cart(dairy, dish["id"], 1, extras=["extra_cheese"])
    with pytest.raises(core.DomainError):
        core.add_to_cart(dairy, dish["id"], 1, extras=["extra_paneer"])
    cart = core.add_to_cart(dairy, dish["id"], 1, extras=["extra_vegetables"])
    assert cart["items"][0]["extras"][0]["price"] == 25

    # No extras on desserts/small sides.
    dessert_user = fresh_user(diet="veg", allergens=[], city="Bengaluru")
    dessert = core.search_dishes(
        dessert_user, query="gulab jamun", safe_only=True, limit=1
    )[0]
    assert dessert["is_main_dish"] is False
    assert dessert["available_extras"] == []
    with pytest.raises(core.DomainError):
        core.add_to_cart(dessert_user, dessert["id"], 1, extras=["extra_cheese"])


def test_extras_persist_through_preview_and_order_and_invalidate_preview():
    user = fresh_user(diet="veg", allergens=["peanut"], city="Bengaluru")
    dish = _safe_dosa(user)
    core.add_to_cart(user, dish["id"], 1, extras=["extra_paneer"])
    preview = core.preview_order(user)
    assert preview["total"] == dish["price"] + 60
    # Changing extras invalidates the confirmation.
    core.set_cart_item_extras(user, dish["id"], ["extra_cheese"])
    with pytest.raises(core.DomainError):
        core.place_order(user, preview["confirmation_id"])
    preview = core.preview_order(user)
    order = core.place_order(user, preview["confirmation_id"])
    assert order["items"][0]["extras"][0]["id"] == "extra_cheese"
    assert order["items"][0]["line_total"] == dish["price"] + 40
    assert order["total"] == dish["price"] + 40


def test_rest_extras_and_group_votes(client, eval_user):
    user, headers, _token = eval_user
    dish = _safe_dosa(user)
    response = client.post(
        "/api/cart/items", headers=headers,
        json={"dish_id": dish["id"], "quantity": 1, "extras": ["extra_cheese"]},
    )
    assert response.status_code == 200, response.text
    item = response.json()["items"][0]
    assert item["extras"][0]["price"] == 40

    group = client.post(
        "/api/groups", headers=headers, json={"name": "Vote test"}
    ).json()["group"]
    code = group["code"]
    response = client.post(
        f"/api/groups/{code}/votes", headers=headers,
        json={"dish_id": dish["id"], "guest_name": "Asha"},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    group = data.get("group") or data
    assert group["vote_options"][0]["vote_count"] == 1
    response = client.request(
        "DELETE", f"/api/groups/{code}/votes", headers=headers,
        json={"dish_id": dish["id"], "guest_name": "Asha"},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert (data.get("group") or data)["vote_options"] == []


# ---------------------------------------------------------------- groups

def test_group_voting_and_split_bill():
    user = fresh_user(diet="veg", allergens=["peanut"], city="Bengaluru")
    dish = _safe_dosa(user)
    group = core.create_group(user, "Friends lunch")
    code = group["code"]
    group = core.vote_group_item(code, dish["id"], "Asha")
    group = core.vote_group_item(code, dish["id"], "Asha")  # same person again
    assert group["vote_options"][0]["vote_count"] == 1
    group = core.vote_group_item(code, dish["id"], "Ravi")
    assert group["vote_options"][0]["vote_count"] == 2
    assert set(group["vote_options"][0]["voters"]) == {"Asha", "Ravi"}

    group = core.add_group_item(code, dish["id"], 1, "Asha")
    group = core.add_group_item(code, dish["id"], 2, "Ravi")
    split = group["split"]
    assert split["total"] == dish["price"] * 3
    assert split["member_count"] == 2
    per_person = {p["name"]: p["total"] for p in split["per_person"]}
    assert per_person["Asha"] == dish["price"]
    assert per_person["Ravi"] == dish["price"] * 2
    assert split["equal_share"] == round(dish["price"] * 3 / 2)

    group = core.remove_group_vote(code, dish["id"], "Asha")
    assert group["vote_options"][0]["vote_count"] == 1


# ---------------------------------------------------------------- frontend

def test_frontend_mood_budget_extras_and_design_hooks():
    assert "What are you in the mood for?" in HTML
    for mood in ("Spicy", "Light and healthy", "Comfort food", "Sweet",
                 "High protein", "Surprise me"):
        assert mood in HTML
    assert "data-mood-prompt" in HTML
    assert "Build my meal in my budget" in HTML
    assert 'id="budget-meal-form"' in HTML
    assert "extra cheese +₹40" in HTML and "extra chicken +₹80" in HTML
    assert 'id="sticky-cart-bar"' in HTML
    assert 'class="bottom-nav"' in HTML
    assert 'id="location-chip"' in HTML
    # Menu has no filters; all dishes shown, popular first.
    assert 'id="menu-filters"' not in HTML
    assert "menu-query" not in HTML and "menu-query" not in JS
    assert "extras-box" in JS and "available_extras" in JS
    assert "restaurant-visual" in JS and "food-tile" in JS
    assert "name-suffix" in JS
    # Live delivery journey stages.
    for stage in ("Order confirmed", "Restaurant is cooking",
                  "Rider picked it up", "On the way", "Delivered"):
        assert stage in JS
    assert "delivery-journey" in JS and "journey-rider" in JS
    # Group voting + split UI.
    assert 'id="group-votes"' in HTML and 'id="group-split"' in HTML
    assert "Vote for dishes" in HTML and "Split the bill" in JS
    assert "voteForGroupDish" in JS and "removeGroupVote" in JS
    # Animations respect reduced motion.
    assert "@keyframes rise" in CSS
    assert "prefers-reduced-motion" in CSS
    assert ".sticky-cart-bar" in CSS and ".bottom-nav" in CSS
    assert ".restaurant-visual" in CSS and ".mood-grid" in CSS


@pytest.mark.parametrize(
    "prompt",
    ["vada are there", "vada", "do you have medu vada", "is dabeli available"],
)
def test_genie_answers_food_availability_questions(prompt):
    user = fresh_user(diet="veg", allergens=["peanut"], city="Bengaluru")
    result = agent.chat(user, prompt)
    assert result["flags"]["options_presented"] is True, result["reply"]
    assert "mood" not in result["reply"].lower()
    names = option_names(result["reply"])
    assert names
    if "vada" in prompt:
        assert all("vada" in name.lower() for name in names), names
    if "dabeli" in prompt:
        # Dabeli is available in Bengaluru but contains peanut for this
        # profile, so Genie answers yes, warns, and shows safe options.
        assert "yes, we do have dabeli" in result["reply"].lower()
        assert "peanut" in result["reply"].lower()


@pytest.mark.parametrize(
    "prompt,word",
    [
        ("idli are there", "idli"),
        ("do you have paneer", "paneer"),
        ("noodles", "noodles"),
        ("gulab jamun available", "gulab jamun"),
    ],
)
def test_genie_talks_like_a_person_for_any_food(prompt, word):
    user = fresh_user(diet="veg", allergens=["peanut"], city="Bengaluru")
    result = agent.chat(user, prompt)
    reply = result["reply"].lower()
    assert word in reply
    assert "mood" not in reply
    assert "why this fits" not in reply
    assert "which one sounds good" in reply
