"""Plain-English UX regression checks for the static web app.

These tests intentionally check user-visible wording and the small pieces
of frontend logic that previously confused a first-time user: impossible
city/cuisine combinations, filters that only worked after pressing Search,
and the saved-restaurants feature.
"""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "static" / "app.js").read_text(encoding="utf-8")


def test_main_titles_explain_the_feature_in_plain_english():
    for title in [
        "How Twiggy Genie works",
        "Find restaurants and food",
        "Ask Genie to order for you",
        "Your food cart",
        "Track your orders",
        "My food preferences",
        "Order together with friends",
        "Saved restaurants",
        "Advanced location settings (optional)",
    ]:
        assert title in HTML
    # Delivery time is explained instead of using the jargon abbreviation.
    assert "Delivery time: no more than (minutes)" in HTML
    assert "Max ETA" not in HTML
    assert "ETA ~" not in JS


def test_cuisine_choices_depend_on_city():
    assert 'Bengaluru: ["Chinese", "Desserts", "North Indian", "South Indian", "Street Food"]' in JS
    assert "function updateCuisineOptions()" in JS
    assert '$("filter-city").addEventListener("change"' in JS


def test_filters_update_automatically_and_empty_state_can_relax():
    assert 'addEventListener("input", scheduleRestaurantLoad)' in JS
    assert 'addEventListener("change", scheduleRestaurantLoad)' in JS
    assert "No restaurants match all of those choices together" in JS
    assert 'data-action="relax-filters"' in JS
    assert 'data-action="clear-filters"' in JS
    assert "function relaxRestaurantFilters()" in JS
    assert "function activeFilterLabels()" in JS


def test_saved_restaurants_use_local_storage_and_survive_rerender():
    assert "twiggy_saved_restaurants_" in JS
    assert "localStorage.setItem(favouritesKey()" in JS
    assert 'data-action="toggle-favourite"' in JS
    assert "function savedRestaurantsMatchingChoices()" in JS
    assert "No saved restaurants yet" in JS
    assert 'id="saved-only"' in HTML


CSS = (ROOT / "static" / "styles.css").read_text(encoding="utf-8")


def test_menus_expand_in_place_with_arrow_toggle():
    # Arrow toggle on every restaurant card, wired to an in-place region.
    assert 'data-action="toggle-menu"' in JS
    assert 'class="menu-arrow"' in JS
    assert 'aria-expanded="${state.expandedMenus.has(r.id)}"' in JS
    assert 'aria-controls="menu-${esc(r.id)}"' in JS
    assert 'class="inline-menu' in JS
    assert 'data-menu-for="${esc(r.id)}"' in JS
    assert "function toggleMenu(restaurantId)" in JS
    assert 'button.setAttribute("aria-expanded", String(open))' in JS
    # Lazy-load + cache, several cards may stay open, cart state preserved.
    assert "state.menuCache" in JS
    assert "state.expandedMenus" in JS
    assert "function refreshOpenMenus()" in JS
    # Arrow rotates and the panel animates, respecting reduced motion.
    assert '.menu-toggle[aria-expanded="true"] .menu-arrow' in CSS
    assert "rotate(180deg)" in CSS
    assert ".inline-menu.is-open" in CSS
    assert "prefers-reduced-motion" in CSS
    # No distant menu panel and no scrolling away to a menu.
    assert "menu-panel" not in HTML
    assert "menu-panel" not in JS
    assert "See dishes and order" not in JS
    assert "See dishes" in JS and "Hide dishes" in JS


def test_diet_and_allergen_conflicts_warn_instead_of_blocking():
    # Add stays enabled for unsafe dishes; only a closed restaurant disables it.
    assert "Cannot add" not in JS
    assert "not safe for you" not in JS
    assert "⚠️ Please check" in JS
    assert "You can still add it — we will ask you to confirm first." in JS
    assert 'data-action="add-to-cart"' in JS
    assert "${closed ? 'disabled" in JS
    assert "Closed — cannot order now" in JS
    # Explicit confirmation sends confirm_override, including for groups
    # and when the backend itself returns GUARDRAIL_BLOCKED.
    assert "Add anyway" in HTML
    assert 'id="override-cancel"' in HTML
    assert "confirm_override: true" in JS
    assert "GUARDRAIL_BLOCKED" in JS
    assert "function confirmOverride(warning)" in JS
    # Voting is never disabled by a warning.
    assert 'data-action="vote-dish"' in JS
    # Overridden items stay flagged in cart/preview/order/group UI.
    assert "Added after your confirmation" in JS
    assert "override_warning" in JS


def test_multi_restaurant_cart_is_grouped_with_free_delivery():
    assert "function sourceGroups(source)" in JS
    assert "source.groups" in JS
    assert "restaurant_count" in JS
    assert "delivered as separate parcels, free delivery from each" in JS
    assert "as separate parcels with free delivery from each" in JS
    assert "Grand total" in JS
    assert "Everything by" in JS
    assert "deliveryFeeText" in JS and '"Free"' in JS
    assert "restaurant-group" in JS and "restaurant-group" in CSS
    # No different-restaurant clear-cart flow remains.
    assert "one restaurant at a time" not in JS
    assert "Started a new cart" not in JS
    # Sticky bar shows the restaurant count when there is more than one.
    assert "` · ${count} restaurants`" in JS


def test_warm_food_hero_and_tinted_background():
    assert 'class="food-hero"' in HTML
    assert 'class="food-hero-art"' in HTML
    assert "<svg" in HTML
    assert 'id="hero-search-form"' in HTML
    assert "hero-float" in HTML and "hero-rider" in HTML
    assert ".food-hero" in CSS
    assert "@keyframes heroFloat" in CSS
    assert "radial-gradient" in CSS
    # Fully offline: no external images, fonts or CDN assets.
    assert "http://" not in HTML and "https://" not in HTML
    assert "url(http" not in CSS and "@import" not in CSS


def test_genie_quick_replies_render_as_working_chips():
    assert "quick_replies" in JS
    assert "function renderQuickReplies(bubble, replies)" in JS
    assert '"chip quick-reply"' in JS
    assert "chip.addEventListener(\"click\", () => sendChat(reply))" in JS
    assert ".quick-replies" in CSS
