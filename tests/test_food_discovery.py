"""Food-first discovery: people search by dish, not restaurant name.

Regression context: "Biryani Express 31" (R031) in Bengaluru is labelled
Desserts and serves Gulab Jamun/Fruit Custard/Rasmalai. Searching
"biryani" inside it showed an empty menu, and searching "biryani" in
Bengaluru returned that desserts place purely because of its name.
"""

from pathlib import Path

from app import core

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "static" / "app.js").read_text(encoding="utf-8")

USER = {
    "id": "discovery-test", "city": "Bengaluru", "diet": "veg",
    "allergens": ["peanut"], "budget": 500, "lat": None, "lng": None,
}


def test_r031_menu_shows_real_dessert_dishes_and_counts():
    menu = core.get_menu(USER, "R031")
    assert menu["restaurant"]["name"] == "Biryani Express 31"
    assert menu["restaurant"]["cuisine"] == "Desserts"
    assert menu["total_dish_count"] == 25
    assert menu["matching_dish_count"] == 25
    assert len(menu["dishes"]) == 25
    # Popular dishes are recognisable base names, safe for this profile.
    assert menu["popular_dishes"] == ["Rasmalai", "Gulab Jamun", "Fruit Custard"]
    assert menu["restaurant"]["popular_dishes"] == menu["popular_dishes"]
    assert menu["restaurant"]["dish_count"] == 25


def test_food_search_matches_dishes_not_misleading_restaurant_names():
    # No Bengaluru restaurant serves a biryani dish in the dataset.
    assert core.search_restaurants(USER, query="biryani") == []
    assert core.search_dishes(USER, query="biryani") == []
    # The full restaurant name still finds the restaurant itself.
    by_name = core.search_restaurants(USER, query="Biryani Express 31")
    assert [r["id"] for r in by_name] == ["R031"]
    assert by_name[0]["matching_dishes"] == []
    assert "Gulab Jamun" in by_name[0]["popular_dishes"]


def test_common_dish_search_returns_restaurants_that_serve_it():
    dosa = core.search_restaurants(USER, query="dosa")
    assert dosa
    for restaurant in dosa:
        assert restaurant["matching_dishes"]
        assert all("dosa" in name.lower() for name in restaurant["matching_dishes"])
        assert restaurant["popular_dishes"]
    dishes = core.search_dishes(USER, query="dosa", limit=100)
    assert dishes
    assert all("dosa" in d["name"].lower() for d in dishes)


def test_biryani_discovery_works_where_biryani_is_served():
    hyderabad = {**USER, "city": "Hyderabad"}
    results = core.search_restaurants(hyderabad, query="biryani", limit=5)
    assert results
    for restaurant in results:
        assert restaurant["matching_dishes"]
        assert all("biryani" in name.lower() for name in restaurant["matching_dishes"])
        # Popular dishes advertised to a veg user are never meat/egg dishes.
        assert not any(
            word in name.lower()
            for name in restaurant["popular_dishes"]
            for word in ("chicken", "mutton", "egg")
        )


def test_menu_search_inside_wrong_restaurant_is_empty_but_explainable():
    menu = core.get_menu(USER, "R031", query="biryani", veg_only=True)
    assert menu["dishes"] == []
    assert menu["matching_dish_count"] == 0
    assert menu["total_dish_count"] == 25
    assert menu["popular_dishes"]  # UI uses these to explain the real menu


def test_frontend_food_discovery_and_menu_without_filters():
    assert "What food do you want?" in HTML
    assert "Popular foods people order" in HTML
    assert 'id="popular-foods"' in HTML
    assert "Type a food you want: dosa, paneer, idli…" in HTML
    # Bengaluru buttons are foods that return results there.
    assert 'Bengaluru: ["Dosa", "Paneer", "Idli", "Noodles", "Pav Bhaji", "Gulab Jamun"]' in JS
    assert "function searchForFood(food, city)" in JS
    assert 'data-action="popular-food"' in JS
    # No filters inside the menu: opening a restaurant always shows
    # all of its dishes immediately, popular dishes first.
    assert 'id="menu-filters"' not in HTML
    assert "menu-query" not in HTML and "menu-query" not in JS
    # Expandable in-place menu (arrow on the card) shows all dishes.
    assert "All dishes are shown below, popular dishes first" in JS
    assert 'aria-expanded' in JS
    assert "/menu?limit=60" in JS
    # Cards and menus explain the actual food.
    assert "Popular dishes here:" in JS
    assert "Serves:" in JS
    assert "Popular here" in JS
    assert "On this menu:" in JS
    assert 'data-action="menu-jump"' in JS
    assert "All ${esc(total ?? dishes.length)} dishes here" in JS
