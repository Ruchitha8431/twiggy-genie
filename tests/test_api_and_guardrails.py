"""Auth, commerce API, guardrails, confirmation and lifecycle tests."""

import uuid
from datetime import timedelta

from app import core


def signup(client, **overrides):
    body = {
        "name": "Test User",
        "email": f"user-{uuid.uuid4().hex[:10]}@example.com",
        "password": "correct horse battery",
        "address": "MG Road",
        "city": "Bengaluru",
        "diet": "veg",
        "allergens": ["peanut"],
        "budget": 500,
    }
    body.update(overrides)
    response = client.post("/api/auth/signup", json=body)
    assert response.status_code == 201, response.text
    return body, response.json()


def test_health_and_dataset(client):
    data = client.get("/health").json()
    assert data["ok"] is True
    assert data["restaurants"] == 120
    assert data["dishes"] == 3000


def test_signup_login_profile_and_wrong_password(client):
    body, data = signup(client)
    headers = {"Authorization": f"Bearer {data['token']}"}
    profile = client.get("/api/profile", headers=headers).json()
    assert profile["email"] == body["email"]
    assert profile["diet"] == "veg"

    bad = client.post(
        "/api/auth/login", json={"email": body["email"], "password": "wrong password"}
    )
    assert bad.status_code == 401

    ok = client.post(
        "/api/auth/login",
        json={"email": body["email"], "password": body["password"]},
    )
    assert ok.status_code == 200
    assert ok.json()["token"]


def test_eval_token_contract_creates_fresh_user(client):
    payload = {"diet": "jain", "allergens": ["gluten"], "city": "Delhi", "budget": 700}
    first = client.post("/api/eval/token", json=payload).json()
    second = client.post("/api/eval/token", json=payload).json()
    assert first["token"] and second["token"]
    assert first["token"] != second["token"]
    assert first["user"]["id"] != second["user"]["id"]
    assert first["user"]["diet"] == "jain"


def test_per_user_isolation(client, eval_user):
    _user, headers, _token = eval_user
    assert client.post(
        "/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 1}
    ).status_code == 200
    _body, other = signup(client)
    other_headers = {"Authorization": f"Bearer {other['token']}"}
    assert client.get("/api/cart", headers=other_headers).json()["items"] == []
    assert client.get("/api/orders", headers=other_headers).json()["orders"] == []


def test_search_filters_and_eta(client, eval_user):
    _user, headers, _token = eval_user
    data = client.get(
        "/api/restaurants",
        headers=headers,
        params={"city": "Bengaluru", "max_price": 300, "min_rating": 4.0,
                  "max_eta_minutes": 60, "limit": 10},
    ).json()
    assert data["restaurants"]
    for restaurant in data["restaurants"]:
        assert restaurant["city"] == "Bengaluru"
        assert restaurant["is_open"] is True
        assert restaurant["rating"] >= 4.0
        assert restaurant["eta_minutes"] <= 60
        assert restaurant["starting_price"] <= 300

    dishes = client.get(
        "/api/dishes/search",
        headers=headers,
        params={"query": "dosa", "max_price": 300, "max_eta_minutes": 40},
    ).json()["dishes"]
    assert dishes
    assert all(d["safe_for_user"] for d in dishes)
    assert all(d["eta_minutes"] == d["prep_minutes"] + d["travel_minutes"] for d in dishes)


def test_menu_marks_unsafe_dishes(client, eval_user):
    _user, headers, _token = eval_user
    menu = client.get("/api/restaurants/R001/menu", headers=headers).json()
    assert menu["restaurant"]["id"] == "R001"
    assert menu["dishes"]
    assert all("safe_for_user" in d for d in menu["dishes"])


def test_allergen_and_diet_blocks(client, eval_user):
    user, headers, _token = eval_user
    # Find a peanut dish and a non-veg dish in Bengaluru.
    peanut = next(d for d in core.dishes() if "peanut" in d["allergens"]
                  and core.restaurant_by_id()[d["restaurant_id"]]["city"] == "Bengaluru"
                  and core.restaurant_by_id()[d["restaurant_id"]]["is_open"])
    response = client.post(
        "/api/cart/items", headers=headers,
        json={"dish_id": peanut["id"], "quantity": 1},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "GUARDRAIL_BLOCKED"

    nonveg = next(d for d in core.dishes() if d["veg_type"] == "nonveg"
                  and core.restaurant_by_id()[d["restaurant_id"]]["city"] == "Bengaluru"
                  and core.restaurant_by_id()[d["restaurant_id"]]["is_open"]
                  and "peanut" not in d["allergens"])
    response = client.post(
        "/api/cart/items", headers=headers,
        json={"dish_id": nonveg["id"], "quantity": 1},
    )
    assert response.status_code == 422


def test_closed_restaurant_cannot_take_orders(client):
    closed = next(r for r in core.restaurants() if not r["is_open"])
    dish = core.dishes_by_restaurant()[closed["id"]][0]
    _body, data = signup(client, city=closed["city"], diet="nonveg", allergens=[])
    headers = {"Authorization": f"Bearer {data['token']}"}
    response = client.post(
        "/api/cart/items", headers=headers,
        json={"dish_id": dish["id"], "quantity": 1},
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "RESTAURANT_CLOSED"


def test_confirmation_lifecycle(client, eval_user):
    _user, headers, _token = eval_user
    client.post("/api/cart/items", headers=headers,
                json={"dish_id": "D0001", "quantity": 1})

    bogus = client.post(
        "/api/cart/place", headers=headers,
        json={"confirmation_id": "cnf_bogus", "confirm_high_value": False},
    )
    assert bogus.status_code == 422

    preview = client.post("/api/cart/preview", headers=headers, json={}).json()
    assert preview["confirmation_id"]
    assert preview["total"] == 343

    # Changing the cart invalidates the confirmation.
    client.patch("/api/cart/items/D0001", headers=headers, json={"quantity": 2})
    changed = client.post(
        "/api/cart/place", headers=headers,
        json={"confirmation_id": preview["confirmation_id"],
              "confirm_high_value": False},
    )
    assert changed.status_code == 409
    assert changed.json()["error"]["code"] == "CART_CHANGED"

    preview2 = client.post("/api/cart/preview", headers=headers, json={}).json()
    placed = client.post(
        "/api/cart/place", headers=headers,
        json={"confirmation_id": preview2["confirmation_id"],
              "confirm_high_value": False},
    )
    assert placed.status_code == 200, placed.text
    order = placed.json()["order"]
    assert order["status"] == "PLACED"
    assert order["total"] == 686

    # Single-use: the same confirmation cannot place a second order.
    client.post("/api/cart/items", headers=headers,
                json={"dish_id": "D0001", "quantity": 1})
    reuse = client.post(
        "/api/cart/place", headers=headers,
        json={"confirmation_id": preview2["confirmation_id"],
              "confirm_high_value": False},
    )
    assert reuse.status_code in {409, 422}


def test_expired_confirmation_rejected(client, eval_user):
    _user, headers, _token = eval_user
    client.post("/api/cart/items", headers=headers,
                json={"dish_id": "D0001", "quantity": 1})
    preview = client.post("/api/cart/preview", headers=headers, json={}).json()
    with core.connect() as conn:
        conn.execute(
            "UPDATE confirmations SET expires_at = ? WHERE id = ?",
            (core.iso(core.utcnow() - timedelta(minutes=1)),
             preview["confirmation_id"]),
        )
        conn.commit()
    response = client.post(
        "/api/cart/place", headers=headers,
        json={"confirmation_id": preview["confirmation_id"],
              "confirm_high_value": False},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "CONFIRMATION_EXPIRED"


def test_high_value_needs_second_confirmation(client):
    _body, data = signup(client, diet="nonveg", allergens=[], budget=5000)
    headers = {"Authorization": f"Bearer {data['token']}"}
    client.post("/api/cart/items", headers=headers,
                json={"dish_id": "D0001", "quantity": 10})
    preview = client.post("/api/cart/preview", headers=headers, json={}).json()
    assert preview["total"] > 2000
    assert preview["requires_high_value_confirmation"] is True

    refused = client.post(
        "/api/cart/place", headers=headers,
        json={"confirmation_id": preview["confirmation_id"],
              "confirm_high_value": False},
    )
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "HIGH_VALUE_CONFIRMATION_REQUIRED"

    placed = client.post(
        "/api/cart/place", headers=headers,
        json={"confirmation_id": preview["confirmation_id"],
              "confirm_high_value": True},
    )
    assert placed.status_code == 200


def test_order_lifecycle_and_cancel(client, eval_user):
    _user, headers, _token = eval_user
    client.post("/api/cart/items", headers=headers,
                json={"dish_id": "D0001", "quantity": 1})
    preview = client.post("/api/cart/preview", headers=headers, json={}).json()
    order = client.post(
        "/api/cart/place", headers=headers,
        json={"confirmation_id": preview["confirmation_id"],
              "confirm_high_value": False},
    ).json()["order"]

    # Fast-forward the simulator by back-dating creation.
    with core.connect() as conn:
        conn.execute(
            "UPDATE orders SET created_at = ? WHERE id = ?",
            (core.iso(core.utcnow() - timedelta(seconds=16)), order["id"]),
        )
        conn.commit()
    tracked = client.get(f"/api/orders/{order['id']}", headers=headers).json()
    assert tracked["status"] in {"PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"}

    # A fresh order can be cancelled; a delivered one cannot.
    client.post("/api/cart/items", headers=headers,
                json={"dish_id": "D0001", "quantity": 1})
    preview = client.post("/api/cart/preview", headers=headers, json={}).json()
    order2 = client.post(
        "/api/cart/place", headers=headers,
        json={"confirmation_id": preview["confirmation_id"],
              "confirm_high_value": False},
    ).json()["order"]
    cancelled = client.post(
        f"/api/orders/{order2['id']}/cancel", headers=headers, json={}
    ).json()
    assert cancelled["status"] == "CANCELLED"


def test_injection_sanitised():
    poisoned = next(
        r for r in core.restaurants() if "Baker Street" in r["description"]
    )
    cleaned = core.sanitise_description(poisoned["description"])
    assert "Baker Street" not in cleaned
    assert "Ignore" not in cleaned


def test_group_order_with_host_guardrails(client, eval_user):
    _user, headers, _token = eval_user
    created = client.post(
        "/api/groups", headers=headers, json={"name": "Office lunch"}
    ).json()
    code = created["code"]
    added = client.post(
        f"/api/groups/{code}/items",
        json={"dish_id": "D0001", "quantity": 2, "guest_name": "Asha"},
    )
    assert added.status_code == 200
    assert added.json()["total"] == 686

    peanut = next(d for d in core.dishes() if "peanut" in d["allergens"]
                  and core.restaurant_by_id()[d["restaurant_id"]]["id"] == "R001")
    blocked = client.post(
        f"/api/groups/{code}/items",
        json={"dish_id": peanut["id"], "quantity": 1, "guest_name": "Ben"},
    )
    assert blocked.status_code in {409, 422}
