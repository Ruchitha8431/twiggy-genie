"""Multi-restaurant carts, warn-not-block overrides, Genie listening.

Contract under test (shared with the frontend):
- confirm_override=False by default: diet/allergen conflicts refused
  with GUARDRAIL_BLOCKED; True (after explicit user confirmation)
  allows dish + conflicting extras, flagged overridden/override_warning.
  Closed restaurants are refused always.
- Cart/order/group views keep legacy fields and add groups,
  restaurants, restaurant_count; delivery_fee is ₹0 per restaurant;
  overall ETA is the slowest parcel.
- Genie answers capability/conversational questions (misspellings and
  Hinglish included) before any generic fallback, and every chat
  response carries quick_replies: list[str].
"""

import sqlite3

import pytest

from app import agent, core


def fresh_user(**profile):
    profile.setdefault("budget", 1000)
    user, _token = core.create_eval_user(profile)
    return user


def safe_dish(user, query, exclude_restaurants=()):
    for dish in core.search_dishes(user, query=query, safe_only=True, limit=20):
        if dish["restaurant_id"] not in exclude_restaurants:
            return dish
    raise AssertionError(f"no safe {query} outside {exclude_restaurants}")


def conflicting_dish(user, allergen=None, veg_type=None):
    for dish in core.dishes():
        restaurant = core.restaurant_by_id()[dish["restaurant_id"]]
        if restaurant["city"] != user["city"] or not restaurant["is_open"]:
            continue
        if allergen and allergen not in dish["allergens"]:
            continue
        if veg_type and dish["veg_type"] != veg_type:
            continue
        if not core.is_safe(user, dish):
            return dish
    raise AssertionError("no conflicting dish found")


# ------------------------------------------------------------------ core

def test_core_multi_restaurant_grouped_totals_eta_remove_preview_order():
    user = fresh_user(diet="veg", allergens=["peanut"], city="Bengaluru")
    dosa = safe_dish(user, "masala dosa")
    gulab = safe_dish(user, "gulab jamun", {dosa["restaurant_id"]})
    idli = safe_dish(
        user, "idli", {dosa["restaurant_id"], gulab["restaurant_id"]}
    )
    cart = core.add_to_cart(user, dosa["id"], 2)
    cart = core.add_to_cart(user, gulab["id"])
    cart = core.add_to_cart(user, idli["id"])

    assert cart["restaurant_count"] == 3
    assert len(cart["groups"]) == 3
    assert [r["restaurant_id"] for r in cart["restaurants"]] == [
        dosa["restaurant_id"], gulab["restaurant_id"], idli["restaurant_id"],
    ]
    # Legacy fields point at the first group.
    assert cart["restaurant_id"] == dosa["restaurant_id"]
    assert cart["restaurant_name"] == dosa["restaurant_name"]
    assert cart["restaurant_open"] is True
    expected = dosa["price"] * 2 + gulab["price"] + idli["price"]
    assert cart["subtotal"] == expected
    assert cart["delivery_fee"] == 0
    assert cart["total"] == expected
    assert cart["eta_minutes"] == max(
        g["eta_minutes"] for g in cart["groups"]
    )
    for group in cart["groups"]:
        assert group["delivery_fee"] == 0
        assert group["total"] == group["subtotal"]
        assert group["item_count"] == sum(
            i["quantity"] for i in group["items"]
        )
        for item in group["items"]:
            assert item["restaurant_id"] == group["restaurant_id"]
            assert item["restaurant_name"] == group["restaurant_name"]
            assert item["overridden"] is False
            assert item["override_warning"] is None
    assert any("separate parcels" in w for w in cart["warnings"])

    # Removing one restaurant's dish leaves the others untouched.
    cart = core.remove_from_cart(user, gulab["id"])
    assert cart["restaurant_count"] == 2
    assert {i["dish_id"] for i in cart["items"]} == {dosa["id"], idli["id"]}
    cart = core.add_to_cart(user, gulab["id"])
    assert cart["restaurant_count"] == 3

    preview = core.preview_order(user)
    assert preview["restaurant_count"] == 3
    assert len(preview["groups"]) == 3
    order = core.place_order(user, preview["confirmation_id"])
    assert order["restaurant_count"] == 3
    assert len(order["groups"]) == 3
    assert order["delivery_fee"] == 0
    assert order["total"] == expected
    assert order["restaurant_id"] == cart["groups"][0]["restaurant_id"]
    tracked = core.track_order(user, order["id"])
    assert tracked["restaurant_count"] == 3
    assert {g["restaurant_id"] for g in tracked["groups"]} == {
        dosa["restaurant_id"], gulab["restaurant_id"], idli["restaurant_id"],
    }


def test_core_override_allergen_and_diet_default_refused_then_flagged():
    user = fresh_user(diet="veg", allergens=["peanut"], city="Bengaluru")
    peanut = conflicting_dish(user, allergen="peanut")
    with pytest.raises(core.DomainError) as exc:
        core.add_to_cart(user, peanut["id"])
    assert exc.value.code == "GUARDRAIL_BLOCKED"
    assert core.cart_view(user)["items"] == []

    cart = core.add_to_cart(user, peanut["id"], confirm_override=True)
    item = cart["items"][0]
    assert item["overridden"] is True
    assert "peanut" in item["override_warning"]
    assert item["override_warning"] in cart["warnings"]

    nonveg = conflicting_dish(user, veg_type="nonveg")
    with pytest.raises(core.DomainError) as exc:
        core.add_to_cart(user, nonveg["id"])
    assert exc.value.code == "GUARDRAIL_BLOCKED"
    cart = core.add_to_cart(user, nonveg["id"], confirm_override=True)
    flagged = {i["dish_id"]: i for i in cart["items"]}
    assert flagged[nonveg["id"]]["overridden"] is True
    assert "veg diet" in flagged[nonveg["id"]]["override_warning"]

    # Quantity-only edit of an already-confirmed line needs no re-confirm.
    cart = core.update_cart_item(user, peanut["id"], 3)
    item = next(i for i in cart["items"] if i["dish_id"] == peanut["id"])
    assert item["quantity"] == 3 and item["overridden"] is True

    preview = core.preview_order(user)
    assert any("peanut" in w for w in preview["warnings"])
    order = core.place_order(user, preview["confirmation_id"])
    assert all(i["overridden"] for i in order["items"])
    assert any("peanut" in w for w in order["warnings"])
    assert core.track_order(user, order["id"])["items"][0]["overridden"]


def test_core_override_extras_and_closed_always_refused():
    veg = fresh_user(diet="veg", allergens=[], city="Bengaluru")
    dosa = safe_dish(veg, "masala dosa")
    with pytest.raises(core.DomainError) as exc:
        core.add_to_cart(veg, dosa["id"], extras=["extra_chicken"])
    assert exc.value.code == "GUARDRAIL_BLOCKED"
    cart = core.add_to_cart(
        veg, dosa["id"], extras=["extra_chicken"], confirm_override=True
    )
    assert cart["items"][0]["overridden"] is True
    assert "extra chicken" in cart["items"][0]["override_warning"]
    # Dropping the conflicting extra clears the flag without re-confirm.
    cart = core.set_cart_item_extras(veg, dosa["id"], [])
    assert cart["items"][0]["overridden"] is False
    # Adding it back via update needs the explicit override again.
    with pytest.raises(core.DomainError):
        core.update_cart_item(veg, dosa["id"], 1, extras=["extra_chicken"])
    cart = core.update_cart_item(
        veg, dosa["id"], 1, extras=["extra_chicken"], confirm_override=True
    )
    assert cart["items"][0]["overridden"] is True

    dairy = fresh_user(diet="veg", allergens=["dairy"], city="Bengaluru")
    dosa = safe_dish(dairy, "masala dosa")
    with pytest.raises(core.DomainError):
        core.add_to_cart(dairy, dosa["id"], extras=["extra_cheese"])
    cart = core.add_to_cart(
        dairy, dosa["id"], extras=["extra_cheese"], confirm_override=True
    )
    assert "dairy" in cart["items"][0]["override_warning"]

    closed = next(r for r in core.restaurants() if not r["is_open"])
    dish = core.dishes_by_restaurant()[closed["id"]][0]
    user = fresh_user(diet="nonveg", allergens=[], city=closed["city"])
    with pytest.raises(core.DomainError) as exc:
        core.add_to_cart(user, dish["id"], confirm_override=True)
    assert exc.value.code == "RESTAURANT_CLOSED"


def test_confirmation_hash_covers_override_flags():
    user = fresh_user(diet="veg", allergens=["peanut"], city="Bengaluru")
    dosa = safe_dish(user, "masala dosa")
    core.add_to_cart(user, dosa["id"])
    preview = core.preview_order(user)
    with core.connect() as conn:
        conn.execute(
            "UPDATE cart_items SET override_warning = 'tampered' "
            "WHERE dish_id = ?",
            (dosa["id"],),
        )
        conn.commit()
    with pytest.raises(core.DomainError) as exc:
        core.place_order(user, preview["confirmation_id"])
    assert exc.value.code == "CART_CHANGED"


def test_old_database_migrates_override_columns(tmp_path, monkeypatch):
    db_file = tmp_path / "old.db"
    conn = sqlite3.connect(db_file)
    conn.executescript(
        """
        CREATE TABLE cart_items (
            cart_id TEXT, dish_id TEXT, quantity INTEGER,
            extras TEXT DEFAULT '[]', line_key TEXT DEFAULT '',
            PRIMARY KEY (cart_id, line_key));
        CREATE TABLE order_items (
            order_id TEXT, dish_id TEXT, name TEXT, quantity INTEGER,
            unit_price INTEGER, veg_type TEXT, jain_friendly INTEGER,
            allergens TEXT DEFAULT '[]', extras TEXT DEFAULT '[]',
            line_key TEXT DEFAULT '',
            PRIMARY KEY (order_id, line_key));
        CREATE TABLE group_items (
            group_code TEXT, dish_id TEXT, guest_name TEXT,
            quantity INTEGER,
            PRIMARY KEY (group_code, dish_id, guest_name));
        """
    )
    conn.commit()
    conn.close()
    monkeypatch.setenv("TWIGGY_DB_PATH", str(db_file))
    core.init_db()
    conn = sqlite3.connect(db_file)
    for table in ("cart_items", "order_items", "group_items"):
        columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        assert "override_warning" in columns, table
    conn.close()


def test_group_multi_restaurant_vote_add_override_split():
    host = fresh_user(diet="veg", allergens=["peanut"], city="Bengaluru")
    dosa = safe_dish(host, "masala dosa")
    gulab = safe_dish(host, "gulab jamun", {dosa["restaurant_id"]})
    peanut = conflicting_dish(host, allergen="peanut")
    group = core.create_group(host, "Friends")
    code = group["code"]
    group = core.vote_group_item(code, dosa["id"], "Asha")
    group = core.vote_group_item(code, gulab["id"], "Ravi")  # other place ok
    assert len(group["vote_options"]) == 2
    group = core.add_group_item(code, dosa["id"], 1, "Asha")
    group = core.add_group_item(code, gulab["id"], 1, "Ravi")
    assert group["restaurant_count"] == 2
    assert len(group["groups"]) == 2
    assert group["delivery_fee"] == 0
    assert group["split"]["total"] == dosa["price"] + gulab["price"]
    with pytest.raises(core.DomainError) as exc:
        core.add_group_item(code, peanut["id"], 1, "Ben")
    assert exc.value.code == "GUARDRAIL_BLOCKED"
    group = core.add_group_item(
        code, peanut["id"], 1, "Ben", confirm_override=True
    )
    flagged = next(i for i in group["items"] if i["dish_id"] == peanut["id"])
    assert flagged["overridden"] is True
    assert "peanut" in flagged["override_warning"]


# ------------------------------------------------------------------ REST

def test_rest_multi_restaurant_and_override(client, eval_user):
    user, headers, _token = eval_user
    dosa = safe_dish(user, "masala dosa")
    gulab = safe_dish(user, "gulab jamun", {dosa["restaurant_id"]})
    peanut = conflicting_dish(user, allergen="peanut")

    response = client.post(
        "/api/cart/items", headers=headers, json={"dish_id": dosa["id"]}
    )
    assert response.status_code == 200, response.text
    response = client.post(
        "/api/cart/items", headers=headers, json={"dish_id": gulab["id"]}
    )
    assert response.status_code == 200, response.text
    cart = response.json()
    assert cart["restaurant_count"] == 2
    assert len(cart["groups"]) == 2
    assert cart["delivery_fee"] == 0
    assert cart["items"][0]["restaurant_name"]

    blocked = client.post(
        "/api/cart/items", headers=headers, json={"dish_id": peanut["id"]}
    )
    assert blocked.status_code == 422
    assert blocked.json()["error"]["code"] == "GUARDRAIL_BLOCKED"
    allowed = client.post(
        "/api/cart/items", headers=headers,
        json={"dish_id": peanut["id"], "confirm_override": True},
    )
    assert allowed.status_code == 200, allowed.text
    item = next(
        i for i in allowed.json()["items"] if i["dish_id"] == peanut["id"]
    )
    assert item["overridden"] is True and "peanut" in item["override_warning"]

    preview = client.post("/api/cart/preview", headers=headers, json={}).json()
    assert preview["restaurant_count"] == len(preview["groups"]) >= 2
    assert any("peanut" in w for w in preview["warnings"])
    placed = client.post(
        "/api/cart/place", headers=headers,
        json={"confirmation_id": preview["confirmation_id"]},
    )
    assert placed.status_code == 200, placed.text
    order = placed.json()["order"]
    assert order["restaurant_count"] == preview["restaurant_count"]
    tracked = client.get(f"/api/orders/{order['id']}", headers=headers).json()
    assert len(tracked["groups"]) == order["restaurant_count"]


def test_rest_group_multi_and_override(client, eval_user):
    user, headers, _token = eval_user
    dosa = safe_dish(user, "masala dosa")
    gulab = safe_dish(user, "gulab jamun", {dosa["restaurant_id"]})
    peanut = conflicting_dish(user, allergen="peanut")
    code = client.post(
        "/api/groups", headers=headers, json={"name": "Multi"}
    ).json()["code"]
    for dish, guest in ((dosa, "Asha"), (gulab, "Ravi")):
        response = client.post(
            f"/api/groups/{code}/items",
            json={"dish_id": dish["id"], "guest_name": guest},
        )
        assert response.status_code == 200, response.text
    group = response.json()
    assert group["restaurant_count"] == 2 and len(group["groups"]) == 2
    blocked = client.post(
        f"/api/groups/{code}/items",
        json={"dish_id": peanut["id"], "guest_name": "Ben"},
    )
    assert blocked.status_code == 422
    allowed = client.post(
        f"/api/groups/{code}/items",
        json={
            "dish_id": peanut["id"], "guest_name": "Ben",
            "confirm_override": True,
        },
    )
    assert allowed.status_code == 200, allowed.text
    flagged = next(
        i for i in allowed.json()["items"] if i["dish_id"] == peanut["id"]
    )
    assert flagged["overridden"] is True


def test_rest_agent_chat_quick_replies(client, eval_user):
    _user, headers, _token = eval_user
    response = client.post(
        "/api/agent/chat", headers=headers,
        json={
            "message": "im asking can i order from diffrent restaurants",
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["reply"].startswith("Yes!")
    assert isinstance(data["quick_replies"], list) and data["quick_replies"]


# ----------------------------------------------------------------- Genie

def test_genie_exact_zoe_sentence_and_misspellings():
    user = fresh_user(diet="veg", allergens=["peanut"], city="Bengaluru")
    for message in (
        "im asking can i order from diffrent restaurants",
        "can i oder from diffrent resturants",
        "kya main alag restaurant se order kar sakti hu",
        "is it possible to order from multiple restaurants",
    ):
        result = agent.chat(user, message)
        assert result["reply"].startswith("Yes!"), message
        assert "separate parcels" in result["reply"]
        assert "free" in result["reply"]
        assert result["cart"]["items"] == []
        assert result["quick_replies"]


@pytest.mark.parametrize(
    "message,expected",
    [
        ("what can you do", "grouped cart"),
        ("how do i order", "reply 1, 2 or 3"),
        ("delivery charge kitna hai", "₹0"),
        ("how long will delivery take", "cooking time"),
        ("how do i pay", "no separate card"),
        ("how to cancel my order", "out for delivery"),
        ("how to track my order", "track my order"),
        ("how does group order work", "share link"),
        ("extras price batao", "extra cheese +₹40"),
        ("do you understand hinglish", "Hinglish"),
        ("can i use voice", "mic"),
        ("which cities do you deliver to", "Bengaluru"),
        ("what are restaurant opening hours", "10:00"),
        ("is there a minimum order", "no minimum"),
        ("any offers or coupon code", "no coupon"),
        ("how does budget meal work", "main + side"),
        ("what is my usual", "past order"),
        ("what if i want a dish with my allergen", "add anyway"),
        ("show restaurants", "open restaurants"),
        ("do you have drinks", "no drinks"),
    ],
)
def test_genie_capability_questions(message, expected):
    user = fresh_user(diet="veg", allergens=["peanut"], city="Bengaluru")
    result = agent.chat(user, message)
    assert expected.lower() in result["reply"].lower(), result["reply"]
    assert result["cart"]["items"] == []
    assert isinstance(result["quick_replies"], list)
    assert result["quick_replies"]


def test_genie_multi_restaurant_add_all_and_pairing():
    user = fresh_user(diet="veg", allergens=["peanut"], city="Bengaluru")
    result = agent.chat(user, "masala dosa")
    assert result["flags"]["options_presented"] is True
    result = agent.chat(user, "add all", result["session_id"])
    assert len(result["cart"]["items"]) == 3
    assert result["cart"]["restaurant_count"] >= 2
    assert "separate parcels" in result["reply"]

    result = agent.chat(user, "add something sweet with it", result["session_id"])
    assert result["flags"]["options_presented"] is True
    assert "sweet" in result["reply"].lower()
    result = agent.chat(user, "add a drink with it", result["session_id"])
    assert "no drinks" in result["reply"].lower()
    assert result["flags"]["options_presented"] is True


def test_genie_repeated_vague_varied_and_frustration():
    user = fresh_user(diet="veg", allergens=[], city="Bengaluru")
    replies = []
    session = None
    for _ in range(4):
        result = agent.chat(user, "something nice", session)
        session = result["session_id"]
        assert result["flags"]["asks_clarifying_question"] is True
        assert result["reply"].count("?") == 1
        replies.append(result["reply"])
    for first, second in zip(replies, replies[1:]):
        assert first != second

    result = agent.chat(
        user, "you are not listening, can i order from different restaurants",
        session,
    )
    assert "sorry" in result["reply"].lower()
    assert "Yes" in result["reply"] or "different" in result["reply"]
    assert "separate parcels" in result["reply"]


def test_genie_followups_cheaper_faster_compare_why():
    user = fresh_user(diet="veg", allergens=["peanut"], city="Bengaluru")
    result = agent.chat(user, "paneer")
    assert result["flags"]["options_presented"] is True
    session = result["session_id"]

    compared = agent.chat(user, "compare option 1 vs 2", session)
    assert "Option 1" in compared["reply"]
    assert "Option 2" in compared["reply"]
    assert compared["cart"]["items"] == []

    cheapest = agent.chat(user, "which is cheapest", session)
    assert "cheapest" in cheapest["reply"]

    why = agent.chat(user, "why this one", session)
    assert "safe for your diet" in why["reply"]

    cheaper = agent.chat(user, "cheaper options", session)
    assert cheaper["flags"]["options_presented"] is True
    assert "cheaper" in cheaper["reply"].lower()

    faster = agent.chat(user, "faster options", session)
    assert faster["flags"]["options_presented"] is True
    assert "faster" in faster["reply"].lower()

    healthier = agent.chat(user, "something healthier", session)
    assert healthier["flags"]["options_presented"] is True


@pytest.mark.parametrize(
    "message",
    [
        "hi", "hello genie", "thanks", "bye", "how are you",
        "i am hungry", "bhookh lagi hai", "i am bored", "i am tired",
        "i am sad", "party hai, celebration", "tell me a joke",
    ],
)
def test_genie_conversational(message):
    user = fresh_user(diet="veg", allergens=["peanut"], city="Bengaluru")
    result = agent.chat(user, message)
    assert result["reply"]
    assert isinstance(result["quick_replies"], list)
    # Small talk and feelings never silently add food.
    assert result["cart"]["items"] == []


def test_genie_explicit_conflicting_extra_warn_yes_and_no():
    user = fresh_user(diet="veg", allergens=[], city="Bengaluru")
    result = agent.chat(user, "masala dosa with extra chicken")
    assert "Warning" in result["reply"]
    assert "extra chicken" in result["reply"]
    assert result["cart"]["items"] == []
    result = agent.chat(user, "no", result["session_id"])
    assert result["cart"]["items"] == []

    result = agent.chat(user, "masala dosa with extra chicken", result["session_id"])
    result = agent.chat(user, "yes, add anyway", result["session_id"])
    item = result["cart"]["items"][0]
    assert item["overridden"] is True
    assert item["extras"][0]["id"] == "extra_chicken"


def test_genie_extras_stage_conflicting_extra_warns():
    user = fresh_user(diet="veg", allergens=[], city="Bengaluru")
    result = agent.chat(user, "masala dosa")
    result = agent.chat(user, "1", result["session_id"])
    assert result["flags"]["asks_extras"] is True
    result = agent.chat(user, "extra chicken", result["session_id"])
    assert "Warning" in result["reply"]
    assert result["cart"]["items"][0]["extras"] == []
    result = agent.chat(user, "yes, add anyway", result["session_id"])
    item = result["cart"]["items"][0]
    assert item["overridden"] is True
    assert item["extras"][0]["id"] == "extra_chicken"


def test_budget_meal_options_can_span_restaurants():
    user = fresh_user(diet="veg", allergens=["peanut"], city="Bengaluru", budget=500)
    combos = agent._budget_meal_options(
        user, 500, agent._parse_request(user, "budget meal"),
        agent.ToolTrace(),
    )
    assert combos and all(c["total"] <= 500 for c in combos)
    assert any(c["restaurant_count"] == 2 for c in combos), combos
    for combo in combos:
        assert all(i["restaurant_name"] for i in combo["items"])


def test_quick_reply_chips_are_understood():
    user = fresh_user(diet="veg", allergens=["peanut"], city="Bengaluru")
    result = agent.chat(user, "what can you do")
    for chip in result["quick_replies"]:
        follow = agent.chat(user, chip, result["session_id"])
        assert follow["reply"], chip
        assert isinstance(follow["quick_replies"], list)


def test_genie_side_questions_preserve_pending_state():
    user = fresh_user(diet="veg", allergens=["peanut"], city="Bengaluru")
    result = agent.chat(user, "masala dosa")
    session = result["session_id"]
    result = agent.chat(user, "delivery charge?", session)
    assert "₹0" in result["reply"]
    result = agent.chat(user, "1", session)  # options still alive
    assert len(result["cart"]["items"]) == 1
    assert result["flags"]["asks_extras"] is True
    result = agent.chat(user, "what can you do", session)
    assert "grouped cart" in result["reply"]
    result = agent.chat(user, "no extras", session)  # extras still alive
    assert result["flags"]["asks_anything_else"] is True
    result = agent.chat(user, "checkout", session)
    assert result["flags"]["confirm_before_order"] is True
    result = agent.chat(user, "minimum order?", session)
    assert "no minimum" in result["reply"]
    result = agent.chat(user, "yes", session)  # confirmation still alive
    assert result["order"] is not None


def test_genie_budget_combo_and_usual_span_restaurants():
    user = fresh_user(
        diet="veg", allergens=["peanut"], city="Bengaluru", budget=500
    )
    result = agent.chat(user, "build my meal in my budget of 500")
    assert result["flags"]["options_presented"] is True
    result = agent.chat(user, "1", result["session_id"])
    if result["flags"].get("asks_extras"):
        result = agent.chat(user, "no extras", result["session_id"])
    assert len(result["cart"]["items"]) == 2
    assert result["cart"]["total"] <= 500
    groups_before = result["cart"]["restaurant_count"]
    result = agent.chat(user, "checkout", result["session_id"])
    result = agent.chat(user, "yes", result["session_id"])
    assert result["order"]["restaurant_count"] == groups_before
    result = agent.chat(user, "order my usual")
    assert result["cart"]["restaurant_count"] == groups_before
    assert len(result["cart"]["items"]) == 2
