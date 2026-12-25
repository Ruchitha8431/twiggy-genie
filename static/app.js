"use strict";
/* Twiggy Genie frontend.
   Same-origin API; bearer token in localStorage under "twiggy_token".
   Every control is wired to the API contract — if the backend is down,
   the user sees a clear error instead of a dead button. */

const TOKEN_KEY = "twiggy_token";
const SESSION_KEY = "twiggy_session_id";
const VOICE_KEY = "twiggy_voice_replies";
const CITIES = ["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"];
const CUISINES = ["Biryani", "Chinese", "Desserts", "Healthy", "North Indian", "Seafood", "South Indian", "Street Food"];
/* Only offer food types that actually exist in the chosen city in the
   supplied dataset. For example, Bengaluru has no Biryani-cuisine
   restaurant, so offering Biryani there would always show no results. */
const CITY_CUISINES = {
  Bengaluru: ["Chinese", "Desserts", "North Indian", "South Indian", "Street Food"],
  Chennai: ["Biryani", "Chinese", "Healthy", "North Indian", "Seafood", "South Indian"],
  Delhi: ["Chinese", "Desserts", "Healthy", "North Indian", "Seafood", "Street Food"],
  Hyderabad: ["Biryani", "Healthy", "Seafood", "South Indian"],
  Mumbai: ["Biryani", "Chinese", "Healthy", "Seafood", "South Indian", "Street Food"],
  Pune: ["Chinese", "Desserts", "North Indian", "South Indian", "Street Food"],
};
/* Common foods that genuinely have safe dishes in each city in the
   supplied dataset (checked for a vegetarian, peanut-avoiding profile).
   Bengaluru, for example, has no biryani/thali/chaat/salad dishes, so
   those buttons are only offered in cities where they return results. */
const CITY_POPULAR_FOODS = {
  Bengaluru: ["Dosa", "Paneer", "Idli", "Noodles", "Pav Bhaji", "Gulab Jamun"],
  Chennai: ["Biryani", "Dosa", "Paneer", "Thali", "Chaat", "Salad"],
  Delhi: ["Paneer", "Thali", "Chaat", "Salad", "Noodles", "Pav Bhaji"],
  Hyderabad: ["Biryani", "Dosa", "Paneer", "Thali", "Chaat", "Salad"],
  Mumbai: ["Biryani", "Dosa", "Paneer", "Thali", "Chaat", "Salad"],
  Pune: ["Dosa", "Paneer", "Noodles", "Pav Bhaji", "Gulab Jamun", "Idli"],
};
/* Where a common food is served, for honest empty-state guidance. */
const FOOD_CITIES = {
  biryani: ["Chennai", "Hyderabad", "Mumbai"],
  thali: ["Chennai", "Delhi", "Hyderabad", "Mumbai"],
  chaat: ["Chennai", "Delhi", "Hyderabad", "Mumbai"],
  salad: ["Chennai", "Delhi", "Hyderabad", "Mumbai"],
  dosa: ["Bengaluru", "Chennai", "Hyderabad", "Mumbai", "Pune"],
  "gulab jamun": ["Bengaluru", "Delhi", "Pune"],
};
const ALLERGENS = ["peanut", "tree_nut", "dairy", "gluten", "soy", "egg", "shellfish"];
const ALLERGEN_LABELS = {
  peanut: "Peanuts", tree_nut: "Tree nuts (such as cashew or almond)",
  dairy: "Milk and dairy", gluten: "Wheat and gluten", soy: "Soya / soy",
  egg: "Egg", shellfish: "Shellfish (such as prawns or crab)",
};
const ORDER_STATUS_LABELS = {
  PLACED: "Order received — waiting for the restaurant",
  ACCEPTED: "Restaurant accepted your order",
  PREPARING: "Restaurant is preparing your food",
  OUT_FOR_DELIVERY: "Your food is on its way",
  DELIVERED: "Delivered — enjoy your meal",
  CANCELLED: "Order cancelled",
};
const ORDER_STEP_LABELS = {
  PLACED: "Order confirmed", ACCEPTED: "Order confirmed",
  PREPARING: "Restaurant is cooking", OUT_FOR_DELIVERY: "On the way",
  DELIVERED: "Delivered",
};
const JOURNEY_STEPS = [
  { key: "confirmed", label: "Order confirmed", icon: "✓" },
  { key: "cooking", label: "Restaurant is cooking", icon: "🍳" },
  { key: "picked", label: "Rider picked it up", icon: "🛵" },
  { key: "way", label: "On the way", icon: "📍" },
  { key: "delivered", label: "Delivered", icon: "🎉" },
];
const JOURNEY_INDEX = { PLACED: 0, ACCEPTED: 0, PREPARING: 1, OUT_FOR_DELIVERY: 3, DELIVERED: 4 };
const CUISINE_ICONS = {
  "South Indian": "🥞", "North Indian": "🍛", Chinese: "🍜", Biryani: "🍚",
  Desserts: "🍮", Healthy: "🥗", Seafood: "🦐", "Street Food": "🌮",
};
const FOOD_ICONS = {
  Dosa: "🥞", Paneer: "🧀", Idli: "🍥", Noodles: "🍜", "Pav Bhaji": "🍞",
  "Gulab Jamun": "🍮", Biryani: "🍚", Thali: "🍱", Chaat: "🌮", Salad: "🥗",
};
const TOOL_LABELS = {
  search_restaurants: "Searched restaurants", search_dishes: "Searched dishes",
  get_menu: "Checked the restaurant menu", add_to_cart: "Added a dish to your cart (with a warning first if needed)",
  view_cart: "Checked your cart", preview_order: "Checked the final total",
  place_order: "Placed the order after your yes", track_order: "Checked delivery progress",
  cancel_order: "Cancelled the order", create_group: "Started a shared order with friends",
  remove_from_cart: "Removed a dish from your cart",
  update_cart_item: "Changed a dish quantity", clear_cart: "Removed all food from your cart",
};
const DIET_LABELS = { veg: "Vegetarian", jain: "Jain", eggetarian: "Eggetarian", nonveg: "Non-vegetarian" };
const ORDER_STEPS = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];

const state = {
  token: localStorage.getItem(TOKEN_KEY) || "",
  user: null,
  restaurants: [],
  selectedRestaurant: null,
  menuDishes: [],
  cart: null,
  orders: [],
  preview: null,
  group: null,
  pendingGroupDishId: "",
  sessionId: localStorage.getItem(SESSION_KEY) || "",
  streaming: false,
  trackingAbort: null,
  trackedOrderId: "",
  lastFocus: null,
  savedOnly: false,
  favourites: [],
  expandedMenus: new Set(),
  menuCache: new Map(),
  pendingOverrideResolve: null,
};

const $ = (id) => document.getElementById(id);
const inr = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 });
const money = (value) => inr.format(Number(value) || 0);

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]
  ));
}
function titleCase(value) {
  return String(value || "").replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}
function allergenLabel(allergen) {
  return ALLERGEN_LABELS[allergen] || titleCase(allergen);
}
function orderStatusLabel(status) {
  return ORDER_STATUS_LABELS[status] || titleCase(status);
}
function spiceLabel(level) {
  const n = Number(level) || 0;
  if (n <= 0) return "No spice";
  return "🌶".repeat(Math.min(n, 5)) + ` spiciness ${n} out of 5`;
}

/* ---------------- toast + busy helpers ---------------- */
let toastTimer = null;
function toast(message, isError = false) {
  const el = $("toast");
  el.textContent = message;
  el.classList.toggle("toast-error", Boolean(isError));
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, 4200);
}
async function withBusy(button, label, fn) {
  const original = button ? button.textContent : "";
  if (button) { button.disabled = true; if (label) button.textContent = label; }
  try { return await fn(); }
  finally { if (button) { button.disabled = false; button.textContent = original; } }
}
function showError(el, err) {
  if (!el) { toast(err.message || String(err), true); return; }
  el.textContent = err.message || String(err);
  el.hidden = false;
}
function clearError(el) { if (el) { el.textContent = ""; el.hidden = true; } }

/* ---------------- API layer ---------------- */
function friendlyNetworkError(err) {
  if (err instanceof TypeError) {
    return new Error("Could not reach the Twiggy backend. Check the server is running, then try again.");
  }
  return err;
}
async function api(path, options = {}) {
  let response;
  try {
    response = await fetch(path, {
      method: options.method || "GET",
      headers: {
        "Content-Type": "application/json",
        ...(state.token ? { Authorization: `Bearer ${state.token}` } : {}),
        ...(options.headers || {}),
      },
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
      signal: options.signal,
    });
  } catch (err) {
    if (err.name === "AbortError") throw err;
    throw friendlyNetworkError(err);
  }
  const text = await response.text();
  let data = {};
  if (text) { try { data = JSON.parse(text); } catch { data = { message: text }; } }
  if (!response.ok) {
    const detail = data.detail || data.message || data.error || `Request failed (${response.status})`;
    const message = Array.isArray(detail)
      ? detail.map((d) => d.msg || JSON.stringify(d)).join("; ")
      : detail && typeof detail === "object"
        ? String(detail.message || detail.detail || JSON.stringify(detail))
        : String(detail);
    if (response.status === 401 && state.token && !path.startsWith("/api/auth/")) {
      handleSessionExpired();
    }
    const error = new Error(message);
    /* Keep the backend error code (e.g. GUARDRAIL_BLOCKED) so the UI can
       offer "Add anyway" instead of treating it as a dead end. */
    error.code = data.code || data.error_code
      || (detail && typeof detail === "object" ? detail.code : "") || "";
    error.data = data;
    throw error;
  }
  return data;
}

/* Parse a fetch() Server-Sent Events stream: blank-line separated blocks,
   each with one or more "data:" lines containing JSON. */
async function readSse(response, onEvent) {
  if (!response.ok) {
    let message = `Request failed (${response.status})`;
    try {
      const data = await response.json();
      message = String(data.detail || data.message || data.error || message);
    } catch { /* keep default message */ }
    if (response.status === 401 && state.token) handleSessionExpired();
    throw new Error(message);
  }
  if (!response.body || !response.body.getReader) {
    throw new Error("Streaming is not supported in this browser.");
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  const dispatch = (block) => {
    const dataLines = block.split(/\r?\n/)
      .filter((line) => line.startsWith("data:"))
      .map((line) => line.slice(5).trim());
    if (!dataLines.length) return;
    const raw = dataLines.join("\n");
    if (raw === "[DONE]") return;
    try { onEvent(JSON.parse(raw)); }
    catch { onEvent({ type: "token", text: raw }); }
  };
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let splitAt;
    while ((splitAt = buffer.search(/\r?\n\r?\n/)) !== -1) {
      const block = buffer.slice(0, splitAt);
      buffer = buffer.slice(splitAt).replace(/^\r?\n\r?\n/, "");
      if (block.trim()) dispatch(block);
    }
  }
  buffer += decoder.decode();
  if (buffer.trim()) dispatch(buffer);
}
async function streamPost(path, body, onEvent) {
  let response;
  try {
    response = await fetch(path, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "text/event-stream",
        ...(state.token ? { Authorization: `Bearer ${state.token}` } : {}),
      },
      body: JSON.stringify(body),
    });
  } catch (err) { throw friendlyNetworkError(err); }
  await readSse(response, onEvent);
}

/* ---------------- small form builders ---------------- */
function fillCitySelect(select, includeAll) {
  select.innerHTML = (includeAll ? '<option value="">All cities</option>' : "")
    + CITIES.map((city) => `<option value="${esc(city)}">${esc(city)}</option>`).join("");
}
function allergenCheckboxes(containerId, prefix) {
  $(containerId).innerHTML = ALLERGENS.map((allergen) => `
    <label class="check-inline" for="${prefix}-${allergen}">
      <input id="${prefix}-${allergen}" type="checkbox" value="${allergen}"> ${esc(allergenLabel(allergen))}
    </label>`).join("");
}
function checkedAllergens(containerId) {
  return [...$(containerId).querySelectorAll("input[type=checkbox]:checked")].map((input) => input.value);
}
function setCheckedAllergens(containerId, allergens) {
  const wanted = new Set(allergens || []);
  $(containerId).querySelectorAll("input[type=checkbox]").forEach((input) => {
    input.checked = wanted.has(input.value);
  });
}
function numberOrNull(value) {
  const n = Number(value);
  return value === "" || value === null || value === undefined || Number.isNaN(n) ? null : n;
}
/* Accept ISO strings or epoch seconds/milliseconds from the backend. */
function toDate(value) {
  if (value === null || value === undefined || value === "") return null;
  const n = Number(value);
  const date = Number.isNaN(n) || typeof value === "string" && /[T-]/.test(value)
    ? new Date(value)
    : new Date(n < 1e12 ? n * 1000 : n);
  return Number.isNaN(date.getTime()) ? null : date;
}

/* ---------------- auth ---------------- */
function setAuthTab(which) {
  const login = which === "login";
  $("tab-login").classList.toggle("is-active", login);
  $("tab-signup").classList.toggle("is-active", !login);
  $("tab-login").setAttribute("aria-selected", String(login));
  $("tab-signup").setAttribute("aria-selected", String(!login));
  $("login-form").hidden = !login;
  $("signup-form").hidden = login;
  clearError($("auth-error"));
  $(login ? "login-email" : "signup-name").focus();
}
function applySession(token, user) {
  state.token = token || "";
  state.user = user || null;
  if (state.token) localStorage.setItem(TOKEN_KEY, state.token);
  else localStorage.removeItem(TOKEN_KEY);
  renderUserChip();
}
function renderUserChip() {
  const user = state.user || {};
  const bits = [user.name || user.email || "Signed in"];
  if (user.city) bits.push(user.city);
  if (user.diet) bits.push(DIET_LABELS[user.diet] || user.diet);
  if (user.budget) bits.push(`usual budget ${money(user.budget)}`);
  $("user-chip").textContent = bits.join(" · ");
  $("user-chip").title = user.email || "";
  const locationChip = $("location-chip");
  if (locationChip) {
    locationChip.textContent = user.city
      ? `📍 Deliver to ${user.city}${user.address ? ` · ${user.address}` : ""}`
      : "📍 Deliver to your city";
  }
}
function showAuth(message) {
  stopTracking();
  $("app-view").hidden = true;
  $("auth-view").hidden = false;
  if (message) showError($("auth-error"), new Error(message));
}
function handleSessionExpired() {
  applySession("", null);
  showAuth("Your session expired. Please log in again.");
}
async function enterApp() {
  $("auth-view").hidden = true;
  $("app-view").hidden = false;
  renderUserChip();
  if (state.user && state.user.city && !$("filter-city").value) {
    $("filter-city").value = state.user.city;
  }
  updateCuisineOptions();
  renderPopularFoods();
  loadFavourites();
  ensureWelcomeMessage();
  await Promise.allSettled([loadRestaurants(), loadCart(), loadOrders(), loadSuggestions()]);
  const groupCode = new URLSearchParams(location.search).get("group");
  if (groupCode) {
    openModal("group-modal");
    $("group-code-input").value = groupCode;
    loadGroup(groupCode).catch((err) => showError($("group-error"), err));
  }
}
async function onLogin(event) {
  event.preventDefault();
  clearError($("auth-error"));
  const email = $("login-email").value.trim();
  const password = $("login-password").value;
  if (!email || !password) { showError($("auth-error"), new Error("Enter your email and password.")); return; }
  try {
    const data = await withBusy($("login-submit"), "Logging in…", () =>
      api("/api/auth/login", { method: "POST", body: { email, password } }));
    applySession(data.token, data.user);
    toast(`Welcome back${data.user && data.user.name ? `, ${data.user.name}` : ""}!`);
    await enterApp();
  } catch (err) { showError($("auth-error"), err); }
}
async function onSignup(event) {
  event.preventDefault();
  clearError($("auth-error"));
  const body = {
    name: $("signup-name").value.trim(),
    email: $("signup-email").value.trim(),
    password: $("signup-password").value,
    address: $("signup-address").value.trim(),
    city: $("signup-city").value,
    diet: $("signup-diet").value,
    allergens: checkedAllergens("signup-allergens"),
    budget: numberOrNull($("signup-budget").value),
  };
  if (body.budget === null) delete body.budget;
  if (!body.name || !body.email || body.password.length < 6) {
    showError($("auth-error"), new Error("Name, email and a password of at least 6 characters are required."));
    return;
  }
  try {
    const data = await withBusy($("signup-submit"), "Creating account…", () =>
      api("/api/auth/signup", { method: "POST", body }));
    applySession(data.token, data.user);
    toast("Account created — welcome to Twiggy Genie!");
    await enterApp();
  } catch (err) { showError($("auth-error"), err); }
}
async function onLogout() {
  await withBusy($("logout"), "Logging out…", async () => {
    try { await api("/api/auth/logout", { method: "POST", body: {} }); }
    catch { /* token is discarded locally either way */ }
  });
  applySession("", null);
  state.cart = null; state.orders = []; state.group = null; state.preview = null; state.savedOnly = false; state.favourites = [];
  state.expandedMenus.clear(); state.menuCache.clear();
  showAuth();
  toast("Logged out.");
}

/* ---------------- browse: restaurants + menu ---------------- */
/* Saved restaurants are kept only in this browser, separately for each
   signed-in person. A small snapshot is stored so the saved list still
   works when the current search choices would hide the restaurant. */
function favouritesKey() {
  const who = state.user && (state.user.id || state.user.email) ? (state.user.id || state.user.email) : "guest";
  return `twiggy_saved_restaurants_${who}`;
}
function loadFavourites() {
  try {
    const parsed = JSON.parse(localStorage.getItem(favouritesKey()) || "[]");
    state.favourites = Array.isArray(parsed) ? parsed.filter((r) => r && r.id) : [];
  } catch { state.favourites = []; }
  updateSavedButton();
  return state.favourites;
}
function saveFavourites() {
  try { localStorage.setItem(favouritesKey(), JSON.stringify(state.favourites)); }
  catch { toast("This browser could not save the restaurant. Your other choices still work.", true); }
  updateSavedButton();
}
function isFavourite(restaurantId) {
  return state.favourites.some((r) => r.id === restaurantId);
}
function updateSavedButton() {
  const button = $("saved-only");
  if (!button) return;
  button.textContent = state.savedOnly
    ? `♥ Showing saved restaurants (${state.favourites.length}) — tap to show all`
    : `♥ Saved restaurants (${state.favourites.length})`;
  button.setAttribute("aria-pressed", String(state.savedOnly));
  button.classList.toggle("is-active", state.savedOnly);
}
function restaurantSnapshot(restaurant, hasVegetarianDish) {
  return {
    id: restaurant.id, name: restaurant.name, city: restaurant.city,
    cuisine: restaurant.cuisine, description: restaurant.description || "",
    rating: restaurant.rating, is_open: restaurant.is_open,
    price_band: restaurant.price_band, distance_km: restaurant.distance_km,
    eta_minutes: restaurant.eta_minutes, safe_dish_count: restaurant.safe_dish_count,
    starting_price: restaurant.starting_price,
    dish_count: restaurant.dish_count,
    popular_dishes: restaurant.popular_dishes || [],
    matching_dishes: restaurant.matching_dishes || [],
    has_vegetarian_dish: hasVegetarianDish,
  };
}
async function toggleFavourite(restaurantId, button) {
  const existing = state.favourites.find((r) => r.id === restaurantId);
  if (existing) {
    state.favourites = state.favourites.filter((r) => r.id !== restaurantId);
    saveFavourites();
    toast(`Removed ${existing.name} from your saved restaurants.`);
    renderRestaurants();
    updateFilterSummary();
    return;
  }
  const restaurant = state.restaurants.find((r) => r.id === restaurantId);
  if (!restaurant) { toast("That restaurant is no longer in the list. Search again, then save it.", true); return; }
  let hasVegetarianDish = null;
  if ($("filter-veg-only").checked || (state.user && ["veg", "jain"].includes(state.user.diet) && restaurant.safe_dish_count > 0)) {
    hasVegetarianDish = true;
  } else {
    try {
      const menu = await withBusy(button, "Saving…", () =>
        api(`/api/restaurants/${encodeURIComponent(restaurantId)}/menu?veg_only=true&limit=1`));
      hasVegetarianDish = Boolean(menu.dishes && menu.dishes.length);
    } catch { hasVegetarianDish = null; }
  }
  state.favourites = [...state.favourites, restaurantSnapshot(restaurant, hasVegetarianDish)];
  saveFavourites();
  toast(`Saved ${restaurant.name}. Tap “Saved restaurants” any time to find it again.`);
  renderRestaurants();
}
function savedRestaurantsMatchingChoices() {
  const query = $("filter-query").value.trim().toLowerCase();
  const city = $("filter-city").value;
  const cuisine = $("filter-cuisine").value;
  const maxPrice = numberOrNull($("filter-max-price").value);
  const minRating = numberOrNull($("filter-min-rating").value);
  const maxEta = numberOrNull($("filter-max-eta").value);
  const vegOnly = $("filter-veg-only").checked;
  return sortRestaurants(state.favourites.filter((r) => {
    if (query && !`${r.name} ${r.cuisine} ${r.city} ${(r.popular_dishes || []).join(" ")} ${(r.matching_dishes || []).join(" ")}`.toLowerCase().includes(query)) return false;
    if (city && r.city !== city) return false;
    if (cuisine && r.cuisine !== cuisine) return false;
    if (maxPrice !== null && (r.starting_price == null || r.starting_price > maxPrice)) return false;
    if (minRating !== null && (r.rating == null || r.rating < minRating)) return false;
    if (maxEta !== null && (r.eta_minutes == null || r.eta_minutes > maxEta)) return false;
    if (vegOnly && r.has_vegetarian_dish === false) return false;
    return true;
  }));
}
function updateCuisineOptions() {
  const city = $("filter-city").value;
  const previous = $("filter-cuisine").value;
  const cuisines = city && CITY_CUISINES[city] ? CITY_CUISINES[city] : CUISINES;
  $("filter-cuisine").innerHTML = '<option value="">All types of food</option>'
    + cuisines.map((c) => `<option value="${esc(c)}">${esc(c)}</option>`).join("");
  $("filter-cuisine").value = cuisines.includes(previous) ? previous : "";
}
function activeFilterLabels() {
  const labels = [];
  if (state.savedOnly) labels.push("saved restaurants only");
  const query = $("filter-query").value.trim();
  if (query) labels.push(`searching for “${query}”`);
  if ($("filter-city").value) labels.push(`city: ${$("filter-city").value}`);
  if ($("filter-cuisine").value) labels.push(`food type: ${$("filter-cuisine").value}`);
  if ($("filter-max-price").value) labels.push(`one dish up to ${money($("filter-max-price").value)}`);
  if ($("filter-min-rating").value) labels.push(`rating ${$("filter-min-rating").value} stars or more`);
  if ($("filter-max-eta").value) labels.push(`delivery within ${$("filter-max-eta").value} minutes`);
  if ($("filter-veg-only").checked) labels.push("vegetarian food only");
  return labels;
}
function updateFilterSummary() {
  const labels = activeFilterLabels();
  $("active-filters").textContent = labels.length
    ? `Showing food with ${labels.length} choice${labels.length === 1 ? "" : "s"}: ${labels.join(" · ")}.`
    : "No extra choices selected — showing restaurants that match your saved food preferences.";
}
function clearRestaurantFilters() {
  $("filter-query").value = "";
  $("filter-city").value = state.user && state.user.city ? state.user.city : "";
  updateCuisineOptions();
  $("filter-cuisine").value = "";
  $("filter-max-price").value = "";
  $("filter-min-rating").value = "";
  $("filter-max-eta").value = "";
  $("filter-veg-only").checked = false;
  $("filter-sort").value = "recommended";
  state.savedOnly = false;
  updateSavedButton();
  return loadRestaurants();
}
function relaxRestaurantFilters() {
  /* One click makes the strictest choices easier without throwing away
     the person's city or vegetarian choice. */
  $("filter-query").value = "";
  $("filter-cuisine").value = "";
  $("filter-min-rating").value = "";
  const price = numberOrNull($("filter-max-price").value);
  $("filter-max-price").value = String(Math.max(300, (price || 0) + 100));
  const eta = numberOrNull($("filter-max-eta").value);
  $("filter-max-eta").value = String(Math.max(45, (eta || 0) + 15));
  state.savedOnly = false;
  updateSavedButton();
  return loadRestaurants();
}
function applyQuickChoice(choice) {
  state.savedOnly = false;
  updateSavedButton();
  $("filter-query").value = "";
  $("filter-city").value = $("filter-city").value || (state.user && state.user.city) || "Bengaluru";
  updateCuisineOptions();
  $("filter-cuisine").value = "";
  $("filter-max-price").value = "";
  $("filter-min-rating").value = "";
  $("filter-max-eta").value = "";
  $("filter-veg-only").checked = false;
  $("filter-sort").value = "recommended";
  if (choice === "under-200") {
    $("filter-max-price").value = "200";
    $("filter-sort").value = "price";
  } else if (choice === "fast") {
    $("filter-max-eta").value = "30";
    $("filter-sort").value = "eta";
  } else if (choice === "top-rated") {
    $("filter-min-rating").value = "4.5";
    $("filter-sort").value = "rating";
  } else if (choice === "vegetarian") {
    $("filter-veg-only").checked = true;
  } else if (choice === "south-indian") {
    if (![...$("filter-cuisine").options].some((o) => o.value === "South Indian")) {
      toast(`South Indian restaurants are not listed in ${$("filter-city").value || "this city"} in the current data. Showing all food types instead.`, true);
    } else {
      $("filter-cuisine").value = "South Indian";
    }
  }
  return loadRestaurants();
}

function renderPopularFoods() {
  const box = $("popular-foods");
  if (!box) return;
  const city = $("filter-city").value || (state.user && state.user.city) || "Bengaluru";
  const foods = CITY_POPULAR_FOODS[city] || CITY_POPULAR_FOODS.Bengaluru;
  const current = $("filter-query").value.trim().toLowerCase();
  box.innerHTML = foods.map((food) => `
    <button class="food-tile popular-food ${current === food.toLowerCase() ? "is-active" : ""}" type="button"
      data-action="popular-food" data-food="${esc(food)}"
      aria-pressed="${current === food.toLowerCase()}"
      aria-label="Show restaurants in ${esc(city)} that serve ${esc(food)}">
      <span class="food-tile-icon" aria-hidden="true">${FOOD_ICONS[food] || "🍽"}</span>
      <span>${esc(food)}</span>
    </button>`).join("");
}
function searchForFood(food, city) {
  /* Food-first discovery: no restaurant name needed, and strict price /
     rating / delivery choices are cleared so the food can be found. */
  state.savedOnly = false;
  updateSavedButton();
  if (city) $("filter-city").value = city;
  if (!$("filter-city").value) $("filter-city").value = (state.user && state.user.city) || "Bengaluru";
  updateCuisineOptions();
  $("filter-query").value = food;
  $("filter-cuisine").value = "";
  $("filter-max-price").value = "";
  $("filter-min-rating").value = "";
  $("filter-max-eta").value = "";
  $("filter-veg-only").checked = false;
  $("filter-sort").value = "recommended";
  renderPopularFoods();
  return loadRestaurants().then(() => {
    $("restaurant-list").scrollIntoView({ behavior: "smooth", block: "start" });
  });
}

function restaurantQuery() {
  const params = new URLSearchParams();
  const add = (key, value) => { if (value !== "" && value !== null && value !== undefined) params.set(key, value); };
  add("query", $("filter-query").value.trim());
  add("city", $("filter-city").value);
  add("cuisine", $("filter-cuisine").value);
  if ($("filter-veg-only").checked) params.set("veg_only", "true");
  add("max_price", $("filter-max-price").value);
  add("min_rating", $("filter-min-rating").value);
  add("max_eta_minutes", $("filter-max-eta").value);
  params.set("limit", "30");
  return params.toString();
}
function sortRestaurants(list) {
  const mode = $("filter-sort").value;
  const sorted = [...list];
  if (mode === "rating") sorted.sort((a, b) => (b.rating || 0) - (a.rating || 0));
  if (mode === "eta") sorted.sort((a, b) => (a.eta_minutes ?? 999) - (b.eta_minutes ?? 999));
  if (mode === "price") sorted.sort((a, b) => (a.starting_price ?? 1e9) - (b.starting_price ?? 1e9));
  return sorted;
}
async function loadRestaurants() {
  const status = $("browse-status");
  renderPopularFoods();
  updateFilterSummary();
  if (state.savedOnly) {
    state.restaurants = savedRestaurantsMatchingChoices();
    renderRestaurants();
    status.textContent = state.favourites.length
      ? `${state.restaurants.length} of your ${state.favourites.length} saved restaurant${state.favourites.length === 1 ? "" : "s"} match the choices above.`
      : "You have not saved any restaurants yet.";
    return;
  }
  status.textContent = "Finding restaurants for you";
  status.classList.add("spinner");
  try {
    const data = await api(`/api/restaurants?${restaurantQuery()}`);
    state.restaurants = sortRestaurants(data.restaurants || []);
    renderRestaurants();
    status.textContent = state.restaurants.length
      ? `${state.restaurants.length} restaurant${state.restaurants.length === 1 ? "" : "s"} found. “Safe for you” means the dish matches your food choices and avoids ingredients you listed.`
      : "No restaurants match all of those choices together.";
  } catch (err) {
    state.restaurants = [];
    $("restaurant-list").innerHTML = `<div class="empty">⚠️ We could not load restaurants: ${esc(err.message)}<br>
      <button class="btn btn-secondary btn-small" type="button" data-action="retry-restaurants">Try again</button></div>`;
    status.textContent = "";
  } finally { status.classList.remove("spinner"); }
}
function renderRestaurants() {
  const list = $("restaurant-list");
  updateSavedButton();
  if (!state.restaurants.length) {
    if (state.savedOnly && !state.favourites.length) {
      list.innerHTML = `<div class="empty">
        <strong>No saved restaurants yet.</strong><br>
        When you see a restaurant you like, tap “Save this restaurant”. It will appear here so you can find it quickly next time.<br>
        <button class="btn btn-primary btn-small" type="button" data-action="show-all-restaurants">Show all restaurants</button>
      </div>`;
    } else if (state.savedOnly) {
      list.innerHTML = `<div class="empty">
        <strong>None of your saved restaurants match those choices.</strong><br>
        Your saved restaurants are still saved. Remove some choices to see them again.<br>
        <span class="btn-row empty-actions">
          <button class="btn btn-primary btn-small" type="button" data-action="clear-filters">Remove all choices</button>
          <button class="btn btn-secondary btn-small" type="button" data-action="show-all-restaurants">Show all restaurants</button>
        </span>
      </div>`;
    } else {
      const food = $("filter-query").value.trim();
      const city = $("filter-city").value || (state.user && state.user.city) || "your city";
      const foodCities = FOOD_CITIES[food.toLowerCase()] || [];
      const elsewhere = foodCities.filter((c) => c !== city);
      list.innerHTML = food && elsewhere.length && !foodCities.includes(city) ? `<div class="empty">
        <strong>No restaurant in ${esc(city)} serves ${esc(food)} in the current food list.</strong><br>
        We only show restaurants that actually serve the dish, even if a restaurant name sounds similar. ${esc(food)} is available in ${esc(elsewhere.join(", "))} — tap a city to look there, or choose a popular food above.<br>
        <span class="btn-row empty-actions">
          ${elsewhere.map((c) => `<button class="btn btn-primary btn-small" type="button" data-action="popular-food" data-food="${esc(food)}" data-city="${esc(c)}">Find ${esc(food)} in ${esc(c)}</button>`).join("")}
          <button class="btn btn-secondary btn-small" type="button" data-action="clear-filters">Show food in ${esc(city)}</button>
        </span>
      </div>` : `<div class="empty">
        <strong>No restaurants match all of those choices together.</strong><br>
        One choice may be too strict — for example, a very low price, a very short delivery time, or a food type that is not available in this city.<br>
        <span class="btn-row empty-actions">
          <button class="btn btn-primary btn-small" type="button" data-action="relax-filters">Show more choices</button>
          <button class="btn btn-secondary btn-small" type="button" data-action="clear-filters">Remove all choices</button>
        </span>
      </div>`;
    }
    return;
  }
  list.innerHTML = state.restaurants.map((r) => {
    const saved = isFavourite(r.id);
    const nameMatch = String(r.name || "").match(/^(.*?)(\s+\d+)$/);
    const displayName = nameMatch
      ? `${esc(nameMatch[1])}<span class="name-suffix">${esc(nameMatch[2])}</span>`
      : esc(r.name);
    const visualDish = (r.popular_dishes && r.popular_dishes[0]) || r.cuisine || "Food";
    return `
    <article class="restaurant-card">
      <div class="restaurant-visual cuisine-${esc(String(r.cuisine || "food").toLowerCase().replace(/\s+/g, "-"))}" aria-hidden="true">
        <span class="restaurant-visual-icon">${CUISINE_ICONS[r.cuisine] || "🍽"}</span>
        <span class="restaurant-visual-dish">${esc(visualDish)}</span>
        ${r.rating != null ? `<span class="rating-pill">★ ${esc(r.rating)}</span>` : ""}
      </div>
      <div class="card-top">
        <h3 title="${esc(r.name)}">${displayName}</h3>
        <span class="badge ${r.is_open ? "badge-open" : "badge-closed"}">${r.is_open ? "Open now" : "Closed now"}</span>
      </div>
      <p class="meta">${esc(r.cuisine)} food · ${esc(r.city)} · Customer rating ★ ${esc(r.rating ?? "not rated yet")}
        ${r.price_band ? `· Price level ${"₹".repeat(Math.min(Number(r.price_band) || 1, 4))}` : ""}</p>
      ${r.description ? `<p class="desc">${esc(r.description)}</p>` : ""}
      ${(r.matching_dishes && r.matching_dishes.length) ? `<p class="serves-line">🍽 Serves: <strong>${esc(r.matching_dishes.join(" · "))}</strong></p>` : ""}
      ${(r.popular_dishes && r.popular_dishes.length) ? `<p class="popular-line">⭐ Popular dishes here: <strong>${esc(r.popular_dishes.join(" · "))}</strong>${r.dish_count ? ` <span class="muted">(${esc(r.dish_count)} dishes on the menu)</span>` : ""}</p>` : ""}
      <ul class="plain-facts">
        ${r.eta_minutes != null ? `<li>🚴 Delivery in about <strong>${esc(r.eta_minutes)} minutes</strong> (cooking + travel)</li>` : ""}
        ${r.distance_km != null ? `<li>📍 About <strong>${esc(r.distance_km)} km</strong> away</li>` : ""}
        ${r.starting_price != null ? `<li>💰 Dishes start at <strong class="price">${money(r.starting_price)}</strong></li>` : ""}
        ${r.safe_dish_count != null ? `<li>✓ <strong>${esc(r.safe_dish_count)} dishes are safe for you</strong> based on your food choices and ingredients to avoid</li>` : ""}
      </ul>
      <div class="btn-row">
        <button class="btn ${r.is_open ? "btn-primary" : "btn-secondary"} btn-small menu-toggle" type="button"
          data-action="toggle-menu" data-id="${esc(r.id)}"
          aria-expanded="${state.expandedMenus.has(r.id)}" aria-controls="menu-${esc(r.id)}"
          aria-label="${state.expandedMenus.has(r.id) ? "Hide" : "See"} dishes at ${esc(r.name)}${r.is_open ? "" : " (closed now)"}">
          <span class="menu-toggle-label">${state.expandedMenus.has(r.id) ? "Hide dishes" : (r.is_open ? "See dishes" : "See dishes (closed now)")}</span>
          <span class="menu-arrow" aria-hidden="true">▾</span>
        </button>
        <button class="btn btn-secondary btn-small save-restaurant ${saved ? "is-saved" : ""}" type="button"
          data-action="toggle-favourite" data-id="${esc(r.id)}" aria-pressed="${saved}"
          aria-label="${saved ? "Remove" : "Save"} ${esc(r.name)} ${saved ? "from" : "to"} your saved restaurants">
          ${saved ? "♥ Saved — tap to remove" : "♡ Save this restaurant"}
        </button>
      </div>
      <div class="inline-menu ${state.expandedMenus.has(r.id) ? "is-open" : ""}" id="menu-${esc(r.id)}"
        data-menu-for="${esc(r.id)}" role="region"
        aria-label="Dishes at ${esc(r.name)}" ${state.expandedMenus.has(r.id) ? "" : "hidden"}>
        <div class="inline-menu-inner">${state.expandedMenus.has(r.id) ? inlineMenuHtml(r.id) : ""}</div>
      </div>
    </article>`;
  }).join("");
  state.expandedMenus.forEach((restaurantId) => {
    if (!state.menuCache.has(restaurantId) && menuContainer(restaurantId)) {
      loadInlineMenu(restaurantId);
    }
  });
}
/* Expandable menus in place: each restaurant card opens its full menu
   directly underneath itself. Menus are lazy-loaded once and cached;
   several cards can stay open at the same time, and nothing scrolls
   away to a distant menu panel. */
function menuContainer(restaurantId) {
  return document.querySelector(`[data-menu-for="${CSS.escape(String(restaurantId))}"]`);
}
function findDish(dishId) {
  for (const entry of state.menuCache.values()) {
    const dish = (entry.dishes || []).find((d) => d.id === dishId);
    if (dish) return dish;
  }
  return (state.menuDishes || []).find((d) => d.id === dishId) || null;
}
function dishWarningText(dish) {
  if (!dish || dish.safe_for_user !== false) return "";
  const reasons = (dish.safety_reasons || []).filter(Boolean).join("; ");
  return reasons || "This dish does not match your saved food choices.";
}
function extraWarningText(extra) {
  if (!extra || extra.safe_for_user !== false) return "";
  const reasons = (extra.safety_reasons || []).filter(Boolean).join("; ");
  return reasons || `${extra.label || "This extra"} does not match your saved food choices.`;
}
function isGuardrailError(err) {
  return Boolean(err) && (err.code === "GUARDRAIL_BLOCKED"
    || /GUARDRAIL_BLOCKED/.test(err.message || ""));
}
function settleOverride(value) {
  const resolve = state.pendingOverrideResolve;
  state.pendingOverrideResolve = null;
  if (resolve) resolve(value);
}
/* Warn, don't block: the person reads the plain warning and decides. */
function confirmOverride(warning) {
  return new Promise((resolve) => {
    settleOverride(false);
    state.pendingOverrideResolve = resolve;
    $("override-warning-text").textContent =
      `⚠️ ${warning} You can still add it if you want to — it is your choice.`;
    openModal("override-modal");
    $("override-cancel").focus();
  });
}
function updateMenuToggleButtons(restaurantId) {
  const open = state.expandedMenus.has(restaurantId);
  document.querySelectorAll(`[data-action="toggle-menu"][data-id="${CSS.escape(String(restaurantId))}"]`)
    .forEach((button) => {
      button.setAttribute("aria-expanded", String(open));
      const label = button.querySelector(".menu-toggle-label");
      const restaurant = state.restaurants.find((r) => r.id === restaurantId);
      if (label) {
        label.textContent = open ? "Hide dishes"
          : (restaurant && restaurant.is_open === false ? "See dishes (closed now)" : "See dishes");
      }
    });
}
function toggleMenu(restaurantId) {
  const container = menuContainer(restaurantId);
  if (state.expandedMenus.has(restaurantId)) {
    state.expandedMenus.delete(restaurantId);
    updateMenuToggleButtons(restaurantId);
    if (container) {
      container.classList.remove("is-open");
      const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      setTimeout(() => {
        if (!state.expandedMenus.has(restaurantId)) container.hidden = true;
      }, reduced ? 0 : 340);
    }
    return;
  }
  state.expandedMenus.add(restaurantId);
  updateMenuToggleButtons(restaurantId);
  if (!container) return;
  const inner = container.querySelector(".inline-menu-inner");
  if (inner && !inner.innerHTML.trim()) inner.innerHTML = inlineMenuHtml(restaurantId);
  container.hidden = false;
  /* Force a reflow so the expand animation runs from the closed state. */
  void container.offsetHeight;
  container.classList.add("is-open");
  if (!state.menuCache.has(restaurantId)) loadInlineMenu(restaurantId);
}
async function loadInlineMenu(restaurantId, force = false) {
  if (!restaurantId) return;
  if (state.menuCache.has(restaurantId) && !force) {
    refreshInlineMenu(restaurantId);
    return;
  }
  const container = menuContainer(restaurantId);
  const inner = container && container.querySelector(".inline-menu-inner");
  if (inner) inner.innerHTML = `<div class="empty spinner">Loading dishes for you</div>`;
  try {
    /* No filters inside the menu: all dishes, popular dishes first. */
    const data = await api(`/api/restaurants/${encodeURIComponent(restaurantId)}/menu?limit=60`);
    const entry = {
      restaurant: data.restaurant || { id: restaurantId },
      dishes: data.dishes || [],
      meta: data,
    };
    state.menuCache.set(restaurantId, entry);
    state.selectedRestaurant = entry.restaurant;
    state.menuDishes = entry.dishes;
    refreshInlineMenu(restaurantId);
  } catch (err) {
    const box = menuContainer(restaurantId);
    const target = box && box.querySelector(".inline-menu-inner");
    if (target) {
      target.innerHTML = `<div class="empty">⚠️ We could not load these dishes: ${esc(err.message)}<br>
        <button class="btn btn-secondary btn-small" type="button" data-action="retry-menu" data-id="${esc(restaurantId)}">Try again</button></div>`;
    }
  }
}
function inlineMenuHtml(restaurantId) {
  const entry = state.menuCache.get(restaurantId);
  if (!entry) return `<div class="empty spinner">Loading dishes for you</div>`;
  return menuHtml(entry.restaurant, entry.dishes, entry.meta);
}
function refreshInlineMenu(restaurantId) {
  const container = menuContainer(restaurantId);
  const inner = container && container.querySelector(".inline-menu-inner");
  if (!inner) return;
  /* Preserve ticked extras while quantities refresh around them. */
  const ticked = new Set([...inner.querySelectorAll(".dish-card")].flatMap((card) =>
    [...card.querySelectorAll(".dish-extra:checked")]
      .map((input) => `${card.dataset.dishId}:${input.value}`)));
  const active = document.activeElement;
  const focusKey = active && inner.contains(active) && active.dataset
    ? `${active.dataset.action || ""}:${active.dataset.id || ""}` : "";
  inner.innerHTML = inlineMenuHtml(restaurantId);
  if (focusKey && focusKey !== ":") {
    const [action, dishId] = focusKey.split(":");
    const replacement = inner.querySelector(
      `[data-action="${action}"][data-id="${CSS.escape(dishId)}"]`);
    if (replacement && !replacement.disabled) replacement.focus({ preventScroll: true });
  }
  inner.querySelectorAll(".dish-card").forEach((card) => {
    card.querySelectorAll(".dish-extra").forEach((input) => {
      input.checked = ticked.has(`${card.dataset.dishId}:${input.value}`);
    });
  });
}
function refreshOpenMenus() {
  state.expandedMenus.forEach((restaurantId) => {
    if (state.menuCache.has(restaurantId)) refreshInlineMenu(restaurantId);
  });
}
function cartLineForDish(dishId) {
  return ((state.cart && state.cart.items) || []).find((i) => i.dish_id === dishId) || null;
}
function vegBadge(dish) {
  if (dish.veg_type === "veg") return `<span class="badge badge-veg">● Veg</span>`;
  if (dish.veg_type === "egg") return `<span class="badge badge-egg">● Egg</span>`;
  return `<span class="badge badge-nonveg">● Non-veg</span>`;
}
function dishBaseName(name) {
  return String(name || "").replace(/\s*\([^)]*\)\s*$/, "").trim();
}
function dishCardHtml(dish, restaurant, popularBases) {
  const closed = restaurant.is_open === false;
  const unsafe = dish.safe_for_user === false;
  const warning = dishWarningText(dish);
  const inCart = cartLineForDish(dish.id);
  const extras = dish.available_extras || [];
  return `
  <article class="dish-card" id="dish-${esc(dish.id)}" data-dish-id="${esc(dish.id)}"
    data-restaurant-id="${esc(restaurant.id || dish.restaurant_id || "")}"
    data-base="${esc(dishBaseName(dish.name).toLowerCase())}">
    <div class="card-top">
      <h4>${vegBadge(dish)} ${esc(dish.name)}</h4>
      <span class="price">${money(dish.price)}</span>
    </div>
    <p class="meta">
      ${dish.jain_friendly ? '<span class="badge badge-soft">Jain-friendly</span>' : ""}
      ${popularBases.has(dishBaseName(dish.name).toLowerCase()) ? '<span class="badge badge-popular">⭐ Popular here</span>' : ""}
      ${unsafe ? '<span class="badge badge-warning">⚠️ Please check</span>' : ""}
      · ${esc(spiceLabel(dish.spice_level))} · ★ ${esc(dish.rating ?? "—")}
      ${dish.prep_minutes != null ? `· cooking time ${esc(dish.prep_minutes)} minutes` : ""}
      ${dish.eta_minutes != null ? `· delivery in about ${esc(dish.eta_minutes)} minutes` : ""}
    </p>
    <p class="meta">Dish code ${esc(dish.id)}${dish.allergens && dish.allergens.length
      ? ` · Contains ingredients some people must avoid: ${esc(dish.allergens.map(allergenLabel).join(", "))}` : " · No listed ingredients that commonly cause allergies"}</p>
    ${closed ? `<p class="safety-note safety-closed">🔒 Closed — cannot order now. You can look at the menu and come back when this restaurant opens.</p>` : ""}
    ${unsafe
      ? `<p class="safety-note safety-warn">⚠️ ${esc(warning)} You can still add it — we will ask you to confirm first.</p>`
      : `<p class="safety-note safety-ok">✓ Safe for you: this matches your food choices and avoids ingredients you listed.</p>`}
    ${extras.length && !closed ? `
    <fieldset class="extras-box">
      <legend>Make it extra tasty? Tick an extra, then add the dish.</legend>
      ${extras.map((extra) => {
        const extraWarning = extraWarningText(extra);
        return `
        <label class="check-inline">
          <input type="checkbox" class="dish-extra" value="${esc(extra.id)}"
            ${extraWarning ? `data-warning="${esc(extraWarning)}"` : ""}>
          ${esc(extra.label)} (+${money(extra.price)})
          ${extraWarning ? `<span class="extra-warning">⚠️ ${esc(extraWarning)}</span>` : ""}
        </label>`;
      }).join("")}
    </fieldset>` : ""}
    <div class="dish-actions">
      ${inCart ? `
      <span class="qty-controls" aria-label="Quantity for ${esc(dish.name)} in your cart">
        <button type="button" data-action="qty-minus" data-id="${esc(dish.id)}" data-line-key="${esc(inCart.line_key || dish.id)}" aria-label="Remove one ${esc(dish.name)}">−</button>
        <span class="qty-value">${esc(inCart.quantity)} in cart</span>
        <button type="button" data-action="qty-plus" data-id="${esc(dish.id)}" data-line-key="${esc(inCart.line_key || dish.id)}" aria-label="Add one more ${esc(dish.name)}" ${closed ? 'disabled title="Closed — cannot order now"' : ""}>+</button>
      </span>` : ""}
      <button class="btn btn-primary btn-small" type="button" data-action="add-to-cart"
        data-id="${esc(dish.id)}" data-restaurant-id="${esc(restaurant.id || dish.restaurant_id || "")}"
        ${closed ? 'disabled title="Closed — cannot order now"' : ""}>
        ${closed ? "Closed — cannot order now" : inCart ? "Add one more" : "Add to my cart"}
      </button>
      <button class="btn btn-secondary btn-small" type="button" data-action="add-to-group"
        data-id="${esc(dish.id)}" ${closed ? 'disabled title="Closed — cannot order now"' : ""}>Add to friends’ order</button>
      <button class="btn btn-secondary btn-small" type="button" data-action="vote-dish"
        data-id="${esc(dish.id)}">Vote with friends</button>
    </div>
  </article>`;
}
function menuHtml(restaurant, dishes, meta = {}) {
  const total = meta.total_dish_count ?? restaurant.dish_count;
  const bits = [restaurant.cuisine ? `Mainly serves ${restaurant.cuisine} food` : "", restaurant.city,
    total != null ? `${total} dishes on the menu` : "",
    restaurant.eta_minutes != null ? `delivery in about ${restaurant.eta_minutes} minutes` : "",
    restaurant.is_open === false ? "Closed now — you can look, but cannot order" : "Open now"].filter(Boolean);
  const head = `
    <div class="inline-menu-head">
      <h3>${restaurant.name ? `Dishes at ${esc(restaurant.name)}` : "Dishes in this restaurant"}</h3>
      <p class="muted small">${esc(bits.join(" · "))}</p>
      <p class="menu-note">All dishes are shown below, popular dishes first. You can add food from more than one restaurant — each restaurant sends its own parcel, with free delivery from each.</p>
    </div>`;
  if (!dishes.length) {
    return `${head}<div class="empty">
      <strong>This restaurant has no dishes to show right now.</strong><br>
      <button class="btn btn-primary btn-small" type="button" data-action="retry-menu" data-id="${esc(restaurant.id || "")}">Try loading the menu again</button>
    </div>`;
  }
  const popular = meta.popular_dishes || restaurant.popular_dishes || [];
  const popularBases = new Set(popular.map((name) => dishBaseName(name).toLowerCase()));
  const ordered = [...dishes].sort((a, b) => {
    const aPopular = popularBases.has(dishBaseName(a.name).toLowerCase()) ? 0 : 1;
    const bPopular = popularBases.has(dishBaseName(b.name).toLowerCase()) ? 0 : 1;
    return aPopular - bPopular || (b.rating || 0) - (a.rating || 0);
  });
  const categories = [...new Set(ordered.map((d) => dishBaseName(d.name)))].slice(0, 8);
  const menuIntro = `
    ${popular.length ? `<div class="popular-here"><h4>⭐ Popular here</h4><p>${esc(popular.join(" · "))}</p></div>` : ""}
    <div class="menu-categories" aria-label="Jump to a food on this menu">
      <strong>On this menu:</strong>
      <span class="btn-row">
        ${categories.map((name) => `<button class="chip" type="button" data-action="menu-jump" data-food="${esc(name)}">${esc(name)}</button>`).join("")}
      </span>
      <span class="muted small">Tap a food to jump to it. All dishes stay on the page.</span>
    </div>
    <h4 class="all-dishes-title">All ${esc(total ?? dishes.length)} dishes here</h4>`;
  return head + menuIntro
    + ordered.map((dish) => dishCardHtml(dish, restaurant, popularBases)).join("");
}

/* ---------------- cart ---------------- */
async function loadCart() {
  try {
    state.cart = await api("/api/cart");
    renderCart();
  } catch (err) {
    $("cart-items").innerHTML = `<div class="empty">⚠️ ${esc(err.message)}<br>
      <button class="btn btn-secondary btn-small" type="button" data-action="retry-cart">Try again</button></div>`;
    $("cart-summary").innerHTML = "";
    $("cart-restaurant").textContent = "";
    $("cart-preview").disabled = true;
    $("cart-clear").disabled = true;
  }
}
/* Multi-restaurant grouping. Uses the backend `groups` array when it is
   present and falls back to grouping the flat items list, so the UI
   works either way. Delivery is free (₹0) from each restaurant. */
function sourceGroups(source) {
  if (!source) return [];
  const items = source.items || [];
  if (Array.isArray(source.groups) && source.groups.length) {
    return source.groups.map((group) => {
      const groupItems = group.items && group.items.length
        ? group.items
        : items.filter((i) => i.restaurant_id === group.restaurant_id);
      const subtotal = group.subtotal
        ?? groupItems.reduce((sum, i) => sum + (Number(i.line_total) || 0), 0);
      const deliveryFee = group.delivery_fee ?? 0;
      return {
        restaurant_id: group.restaurant_id,
        restaurant_name: group.restaurant_name || "Restaurant",
        restaurant_open: group.restaurant_open,
        items: groupItems,
        subtotal,
        delivery_fee: deliveryFee,
        total: group.total ?? (subtotal + deliveryFee),
        eta_minutes: group.eta_minutes ?? source.eta_minutes ?? null,
        item_count: group.item_count
          ?? groupItems.reduce((sum, i) => sum + (Number(i.quantity) || 0), 0),
      };
    }).filter((group) => group.items.length);
  }
  if (!items.length) return [];
  const byRestaurant = new Map();
  items.forEach((item) => {
    const key = item.restaurant_id || item.restaurant_name
      || source.restaurant_id || source.restaurant_name || "restaurant";
    if (!byRestaurant.has(key)) {
      byRestaurant.set(key, {
        restaurant_id: item.restaurant_id || source.restaurant_id || key,
        restaurant_name: item.restaurant_name || source.restaurant_name || "Restaurant",
        restaurant_open: item.restaurant_open,
        items: [],
        eta_minutes: item.eta_minutes ?? source.eta_minutes ?? null,
      });
    }
    byRestaurant.get(key).items.push(item);
  });
  const groups = [...byRestaurant.values()];
  return groups.map((group) => {
    const subtotal = group.items.reduce((sum, i) => sum + (Number(i.line_total) || 0), 0);
    const deliveryFee = groups.length === 1 ? (source.delivery_fee ?? 0) : 0;
    return {
      ...group,
      subtotal,
      delivery_fee: deliveryFee,
      total: subtotal + deliveryFee,
      item_count: group.items.reduce((sum, i) => sum + (Number(i.quantity) || 0), 0),
    };
  });
}
function restaurantCountOf(source, groups) {
  return (source && source.restaurant_count) || groups.length || 0;
}
function overallEtaOf(source, groups) {
  const etas = groups.map((g) => Number(g.eta_minutes)).filter((n) => n > 0);
  if (etas.length) return Math.max(...etas);
  return source && source.eta_minutes != null ? Number(source.eta_minutes) : null;
}
function deliveryFeeText(fee) {
  return Number(fee) > 0 ? money(fee) : "Free";
}
function overrideWarningHtml(item) {
  const warning = item.override_warning
    || (item.overridden ? "This dish does not match your saved food choices." : "")
    || (item.safe_for_user === false
      ? ((item.safety_reasons || []).join("; ") || "This dish does not match your saved food choices.")
      : "");
  if (!warning && !item.overridden) return "";
  return `<span class="override-warning">⚠️ Added after your confirmation: ${esc(warning)}</span>`;
}
function cartLineHtml(item) {
  return `
    <div class="cart-line">
      <div>
        <strong>${esc(item.name)}</strong>
        ${overrideWarningHtml(item)}
        ${(item.extras || []).map((extra) => `
          <div class="cart-extra">+ ${esc(extra.label)} (${money(extra.price)} each)
            <button type="button" class="link-btn" data-action="remove-extra"
              data-id="${esc(item.dish_id)}" data-line-key="${esc(item.line_key || item.dish_id)}"
              data-extra="${esc(extra.id)}" aria-label="Remove ${esc(extra.label)} from ${esc(item.name)}">remove extra</button>
          </div>`).join("")}
        <div class="meta">${money(item.unit_total ?? item.unit_price)} for one${(item.extras || []).length ? " including extras" : ""} · total for ${esc(item.quantity)}: <span class="price">${money(item.line_total)}</span></div>
      </div>
      <div class="qty-controls" aria-label="Quantity for ${esc(item.name)}">
        <button type="button" data-action="qty-minus" data-id="${esc(item.dish_id)}" data-line-key="${esc(item.line_key || item.dish_id)}" aria-label="Remove one ${esc(item.name)}">−</button>
        <span class="qty-value">${esc(item.quantity)}</span>
        <button type="button" data-action="qty-plus" data-id="${esc(item.dish_id)}" data-line-key="${esc(item.line_key || item.dish_id)}" aria-label="Add one more ${esc(item.name)}">+</button>
        <button type="button" data-action="remove-item" data-id="${esc(item.dish_id)}" data-line-key="${esc(item.line_key || item.dish_id)}" aria-label="Remove ${esc(item.name)} from cart" title="Remove this dish">🗑</button>
      </div>
    </div>`;
}
function previewLineHtml(item) {
  return `
    <div class="preview-row"><span>${esc(item.quantity)} × ${esc(item.name)}${(item.extras || []).length
      ? `<br><span class="muted small">with ${(item.extras || []).map((e) => `${esc(e.label.toLowerCase())} (+${money(e.price)})`).join(", ")}</span>` : ""}
      ${overrideWarningHtml(item)}</span><span>${money(item.line_total)}</span></div>`;
}
function groupHeadingHtml(group, count) {
  return `
    <div class="restaurant-group-head">
      <h3>🍽 ${esc(group.restaurant_name)}</h3>
      <span class="muted small">${group.restaurant_open === false
        ? "🔒 Closed now"
        : group.eta_minutes != null ? `delivery in about ${esc(group.eta_minutes)} minutes` : ""}</span>
    </div>
    ${count > 1 ? `<p class="muted small parcel-note">This restaurant sends its own parcel · delivery ${deliveryFeeText(group.delivery_fee)}</p>` : ""}`;
}
function renderCart() {
  const cart = state.cart || { items: [], total: 0, subtotal: 0, item_count: 0 };
  const items = cart.items || [];
  const groups = sourceGroups(cart);
  const count = restaurantCountOf(cart, groups);
  const overallEta = overallEtaOf(cart, groups);
  $("cart-restaurant").textContent = !items.length ? ""
    : count > 1
      ? `Food from ${count} restaurants. Each restaurant sends its own parcel, with free delivery from each.`
      : `Food from ${(groups[0] && groups[0].restaurant_name) || cart.restaurant_name || "one restaurant"}. You can add food from another restaurant too — it will come as a separate parcel, with free delivery.`;
  if (!items.length) {
    $("cart-items").innerHTML = `<div class="empty"><strong>Your cart is empty.</strong><br>Choose a dish from a restaurant, or ask Genie to find food for you.</div>`;
  } else {
    $("cart-items").innerHTML = groups.map((group) => `
      <section class="restaurant-group" aria-label="Food from ${esc(group.restaurant_name)}">
        ${groupHeadingHtml(group, count)}
        ${group.items.map(cartLineHtml).join("")}
        <div class="group-totals">
          <div class="row"><span>Food from ${esc(group.restaurant_name)}</span><span>${money(group.subtotal)}</span></div>
          <div class="row"><span>Delivery from ${esc(group.restaurant_name)}</span><span>${deliveryFeeText(group.delivery_fee)}</span></div>
          ${group.eta_minutes != null ? `<div class="row"><span>Delivery time</span><span>about ${esc(group.eta_minutes)} minutes</span></div>` : ""}
        </div>
      </section>`).join("");
  }
  const budget = state.user && Number(state.user.budget) > 0 ? Number(state.user.budget) : null;
  const total = Number(cart.total) || 0;
  const budgetPercent = budget ? Math.min(100, Math.round((total / budget) * 100)) : 0;
  const budgetNote = budget
    ? total <= budget
      ? `<p class="budget-note budget-ok">✓ This is within your usual budget of ${money(budget)} — you have ${money(budget - total)} left.</p>`
      : `<p class="budget-note budget-over">⚠️ This is ${money(total - budget)} more than your usual budget of ${money(budget)}. You can remove a dish, or continue if you are happy to spend more.</p>`
    : `<p class="budget-note">You have not set a usual budget. You can add one in “My food preferences”.</p>`;
  const warnings = cart.warnings || [];
  $("cart-summary").innerHTML = items.length ? `
    <div class="row"><span>Food total (${esc(cart.item_count ?? items.length)} item${(cart.item_count ?? items.length) === 1 ? "" : "s"}${count > 1 ? ` from ${count} restaurants` : ""})</span><span>${money(cart.subtotal ?? cart.total)}</span></div>
    <div class="row"><span>Delivery${count > 1 ? " (free from each restaurant)" : ""}</span><span>${deliveryFeeText(cart.delivery_fee)}</span></div>
    ${overallEta != null ? `<div class="row"><span>Everything by</span><span>about ${esc(overallEta)} minutes</span></div>` : ""}
    <div class="row total"><span>Grand total to pay</span><span>${money(cart.total)}</span></div>
    ${warnings.length ? `<div class="alert alert-warn" role="alert">⚠️ ${warnings.map(esc).join("<br>⚠️ ")}</div>` : ""}
    ${budget ? `<div class="budget-meter" role="img" aria-label="Cart total ${money(total)} compared with your usual budget ${money(budget)}"><span style="width:${budgetPercent}%"></span></div>` : ""}
    ${budgetNote}` : "";
  $("cart-preview").disabled = !items.length;
  $("cart-clear").disabled = !items.length;
  const sticky = $("sticky-cart-bar");
  if (sticky) {
    sticky.hidden = !items.length;
    $("sticky-cart-text").textContent = items.length
      ? `🛒 ${cart.item_count ?? items.length} item${(cart.item_count ?? items.length) === 1 ? "" : "s"} · ${money(cart.total)}${count > 1 ? ` · ${count} restaurants` : (groups[0] ? ` · ${groups[0].restaurant_name}` : "")}`
      : "Your cart is empty";
    sticky.classList.remove("cart-pulse");
    void sticky.offsetWidth;
    if (items.length) sticky.classList.add("cart-pulse");
  }
  /* Keep quantity controls inside open menus in step with the cart,
     without closing any menu or losing ticked extras. */
  refreshOpenMenus();
}
async function cartMutation(button, label, request, successMessage) {
  try {
    state.cart = await withBusy(button, label, request);
    state.preview = null;
    renderCart();
    if (successMessage) toast(successMessage);
  } catch (err) { toast(err.message, true); }
}
async function addToCart(dishId, button) {
  const card = button && button.closest ? button.closest(".dish-card") : null;
  const dish = findDish(dishId);
  const extras = card
    ? [...card.querySelectorAll(".dish-extra:checked")].map((input) => input.value)
    : [];
  const extraWarnings = card
    ? [...card.querySelectorAll(".dish-extra:checked")]
      .map((input) => input.dataset.warning).filter(Boolean)
    : (dish ? (dish.available_extras || [])
      .filter((extra) => extras.includes(extra.id)).map(extraWarningText).filter(Boolean) : []);
  const warnings = [dishWarningText(dish), ...extraWarnings].filter(Boolean);
  let confirmed = false;
  if (warnings.length) {
    confirmed = await confirmOverride(warnings.join(" "));
    if (!confirmed) { toast("Nothing was added — your cart is unchanged."); return; }
  }
  const previousRestaurantIds = new Set(
    sourceGroups(state.cart).map((g) => String(g.restaurant_id)));
  const attempt = () => withBusy(button, "Adding…", () =>
    api("/api/cart/items", {
      method: "POST",
      body: { dish_id: dishId, quantity: 1, extras,
        ...(confirmed ? { confirm_override: true } : {}) },
    }));
  const finish = () => {
    state.preview = null;
    renderCart();
    const groups = sourceGroups(state.cart);
    const count = restaurantCountOf(state.cart, groups);
    const addedNewRestaurant = groups.some(
      (g) => !previousRestaurantIds.has(String(g.restaurant_id)));
    if (count > 1 && addedNewRestaurant) {
      toast(`Added — your cart now has food from ${count} restaurants, delivered as separate parcels, free delivery from each.`);
    } else if (confirmed) {
      toast("Added to your cart, as you confirmed. The warning stays shown in your cart.");
    } else {
      toast(extras.length
        ? "Added to your cart with your chosen extras."
        : "Added to your cart. You can add more dishes, from this or another restaurant.");
    }
  };
  try {
    state.cart = await attempt();
    finish();
  } catch (err) {
    if (/closed/i.test(err.message || "")) {
      toast("Closed — cannot order now. Please choose an open restaurant.", true);
      return;
    }
    /* The backend warned about a diet/allergen conflict we did not know
       about in advance: show its plain warning and let the person decide. */
    if (!confirmed && (isGuardrailError(err)
        || /does not match|doesn't match|allergen|contains/i.test(err.message || ""))) {
      confirmed = await confirmOverride(err.message);
      if (!confirmed) { toast("Nothing was added — your cart is unchanged."); return; }
      try {
        state.cart = await attempt();
        finish();
      } catch (err2) { toast(err2.message, true); }
      return;
    }
    toast(err.message, true);
  }
}
async function changeQuantity(dishId, delta, button, lineKey) {
  const item = ((state.cart && state.cart.items) || []).find(
    (i) => (lineKey ? (i.line_key || i.dish_id) === lineKey : i.dish_id === dishId)
  );
  if (!item) { await loadCart(); return; }
  const next = item.quantity + delta;
  const key = item.line_key || item.dish_id;
  if (next <= 0) {
    await cartMutation(button, "…",
      () => api(`/api/cart/items/${encodeURIComponent(dishId)}?line_key=${encodeURIComponent(key)}`,
        { method: "DELETE" }), "Removed from your cart.");
  } else {
    await cartMutation(button, "…",
      () => api(`/api/cart/items/${encodeURIComponent(dishId)}`, {
        method: "PATCH", body: { quantity: next, line_key: key },
      }));
  }
}
async function removeExtra(dishId, lineKey, extraId, button) {
  const item = ((state.cart && state.cart.items) || []).find(
    (i) => (i.line_key || i.dish_id) === lineKey
  );
  if (!item) { await loadCart(); return; }
  const remaining = (item.extras || []).map((e) => e.id).filter((id) => id !== extraId);
  await cartMutation(button, "Removing…",
    () => api(`/api/cart/items/${encodeURIComponent(dishId)}/extras`, {
      method: "POST", body: { extras: remaining, line_key: lineKey },
    }), "Extra removed. The dish itself is still in your cart.");
}

/* ---------------- preview + place order ---------------- */
async function previewOrder() {
  clearError($("preview-error"));
  try {
    const preview = await withBusy($("cart-preview"), "Checking your order…", () =>
      api("/api/cart/preview", { method: "POST", body: {} }));
    state.preview = preview;
    renderPreview(preview);
    openModal("preview-modal");
  } catch (err) { toast(err.message, true); }
}
function renderPreview(preview) {
  const cart = preview.cart || state.cart || { items: [] };
  const source = (preview.groups || preview.items) ? { ...cart, ...preview, items: preview.items || cart.items } : cart;
  const groups = sourceGroups(source);
  const count = restaurantCountOf(source, groups);
  const overallEta = overallEtaOf(source, groups);
  const warnings = preview.warnings || cart.warnings || [];
  const expiryDate = toDate(preview.expires_at);
  const expires = expiryDate
    ? expiryDate.toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" })
    : "";
  $("preview-body").innerHTML = `
    <p class="muted small">${count > 1
      ? `Food from <strong>${count} restaurants</strong>, delivered as separate parcels with free delivery from each. `
      : groups[0] ? `Food from <strong>${esc(groups[0].restaurant_name)}</strong>. ` : ""}
      Please check every dish and the total. This check stays valid ${expires ? `until ${esc(expires)}` : "for a short time"}; after that, check the order again before placing it.</p>
    ${groups.map((group) => `
      <section class="restaurant-group" aria-label="Food from ${esc(group.restaurant_name)}">
        ${groupHeadingHtml(group, count)}
        ${group.items.map(previewLineHtml).join("")}
        <div class="preview-row"><span>Food from ${esc(group.restaurant_name)}</span><span>${money(group.subtotal)}</span></div>
        <div class="preview-row"><span>Delivery from ${esc(group.restaurant_name)}</span><span>${deliveryFeeText(group.delivery_fee)}</span></div>
        ${group.eta_minutes != null ? `<div class="preview-row"><span>Delivery time</span><span>about ${esc(group.eta_minutes)} minutes</span></div>` : ""}
      </section>`).join("")}
    ${overallEta != null ? `<div class="preview-row"><span>Everything by</span><span>about ${esc(overallEta)} minutes</span></div>` : ""}
    <div class="preview-row total"><span>Grand total you will pay</span><span>${money(preview.total ?? cart.total)}</span></div>
    ${warnings.length ? `<div class="alert alert-warn" role="alert">⚠️ ${warnings.map(esc).join("<br>⚠️ ")}</div>` : ""}`;
  const needsHighValue = Boolean(preview.requires_high_value_confirmation);
  $("high-value-row").hidden = !needsHighValue;
  $("high-value-confirm").checked = false;
  updatePlaceButton();
}
function updatePlaceButton() {
  const needsHighValue = Boolean(state.preview && state.preview.requires_high_value_confirmation);
  $("preview-place").disabled = !state.preview || (needsHighValue && !$("high-value-confirm").checked);
}
async function placeOrder() {
  if (!state.preview) return;
  clearError($("preview-error"));
  try {
    const data = await withBusy($("preview-place"), "Placing your order…", () =>
      api("/api/cart/place", {
        method: "POST",
        body: {
          confirmation_id: state.preview.confirmation_id,
          confirm_high_value: $("high-value-confirm").checked,
        },
      }));
    const order = data.order || data;
    state.preview = null;
    closeModal("preview-modal");
    toast(`Your order is placed${order && order.id ? ` (${order.id})` : ""}. You can track it below.`);
    await Promise.allSettled([loadCart(), loadOrders()]);
    if (order && order.id) trackOrder(order.id);
    appendGenieMessage(`✅ Order placed${order && restaurantCountOf(order, sourceGroups(order)) > 1 ? ` from ${restaurantCountOf(order, sourceGroups(order))} restaurants, as separate parcels with free delivery from each` : order && order.restaurant_name ? ` from ${order.restaurant_name}` : ""}`
      + `${order && order.total != null ? ` for ${money(order.total)}` : ""}. `
      + `${orderStatusLabel((order && order.status) || "PLACED")}. Watch “Track your orders” for live updates.`);
  } catch (err) {
    showError($("preview-error"), err);
    if (/expir|confirmation/i.test(err.message)) {
      state.preview = null;
      updatePlaceButton();
      $("preview-body").insertAdjacentHTML("beforeend",
        `<p class="alert alert-warn">This order check is no longer valid, so nothing was ordered. Close this, then tap “Check order before placing it” again.</p>`);
    }
  }
}

/* ---------------- orders + live tracking ---------------- */
async function loadOrders() {
  try {
    const data = await api("/api/orders");
    state.orders = data.orders || [];
    renderOrders();
  } catch (err) {
    $("order-list").innerHTML = `<div class="empty">⚠️ ${esc(err.message)}<br>
      <button class="btn btn-secondary btn-small" type="button" data-action="retry-orders">Try again</button></div>`;
  }
}
function orderItemsText(order) {
  const groups = sourceGroups(order);
  const count = restaurantCountOf(order, groups);
  if (count > 1) {
    return groups.map((group) => `${group.restaurant_name}: `
      + group.items.map((i) => `${i.quantity} × ${i.name}`).join(", ")).join(" · ");
  }
  return (order.items || []).map((i) => {
    const extras = (i.extras || []).map((e) => e.label.toLowerCase()).join(", ");
    return `${i.quantity} × ${i.name}${extras ? ` with ${extras}` : ""}`;
  }).join(", ");
}
function groupedOrderHtml(order) {
  const groups = sourceGroups(order);
  const count = restaurantCountOf(order, groups);
  if (!groups.length) return "";
  return groups.map((group) => `
    <section class="restaurant-group" aria-label="Food from ${esc(group.restaurant_name)}">
      ${groupHeadingHtml(group, count)}
      ${group.items.map(previewLineHtml).join("")}
      <div class="preview-row"><span>Food from ${esc(group.restaurant_name)}</span><span>${money(group.subtotal)}</span></div>
      <div class="preview-row"><span>Delivery from ${esc(group.restaurant_name)}</span><span>${deliveryFeeText(group.delivery_fee)}</span></div>
    </section>`).join("");
}
function canCancel(order) {
  return !["DELIVERED", "CANCELLED", "OUT_FOR_DELIVERY"].includes(order.status);
}
function renderOrders() {
  const list = $("order-list");
  if (!state.orders.length) {
    list.innerHTML = `<div class="empty"><strong>You have not placed an order yet.</strong><br>After you order, you can follow the food here until it is delivered.</div>`;
    return;
  }
  list.innerHTML = state.orders.map((order) => {
    const groups = sourceGroups(order);
    const count = restaurantCountOf(order, groups);
    const overallEta = overallEtaOf(order, groups);
    return `
    <article class="order-card">
      <div class="card-top">
        <strong>${count > 1 ? `Food from ${count} restaurants` : esc(order.restaurant_name || (groups[0] && groups[0].restaurant_name) || "Order")}</strong>
        <span class="status status-${esc(order.status)}">${esc(orderStatusLabel(order.status))}</span>
      </div>
      <p class="meta">Order code ${esc(order.id)} · Grand total ${money(order.total)}
        ${overallEta != null ? `· everything by about ${esc(overallEta)} minutes` : ""}
        ${order.created_at ? `· ${esc((toDate(order.created_at) || new Date()).toLocaleString("en-IN"))}` : ""}</p>
      ${count > 1 ? `<p class="muted small">Separate parcels, free delivery from each restaurant.</p>` : ""}
      ${order.items && order.items.length ? `<p class="desc">${esc(orderItemsText(order))}</p>` : ""}
      ${(order.items || []).map(overrideWarningHtml).join("")}
      <div class="btn-row">
        <button class="btn btn-primary btn-small" type="button" data-action="track-order" data-id="${esc(order.id)}">See live delivery updates</button>
        ${canCancel(order)
          ? `<button class="btn btn-secondary btn-small" type="button" data-action="cancel-order" data-id="${esc(order.id)}">Cancel this order</button>`
          : ""}
      </div>
    </article>`;
  }).join("");
}
function renderOrderDetail(order, liveNote) {
  const detail = $("order-detail");
  detail.hidden = false;
  const journeyIndex = JOURNEY_INDEX[order.status] ?? 0;
  const journeyPercent = Math.round((journeyIndex / (JOURNEY_STEPS.length - 1)) * 100);
  const progress = order.status === "CANCELLED"
    ? `<p class="alert alert-error">This order was cancelled, so no food will be delivered.</p>`
    : `<div class="delivery-journey" aria-label="Live delivery journey: ${esc(orderStatusLabel(order.status))}">
        <div class="journey-track">
          <span class="journey-fill" style="width:${journeyPercent}%"></span>
          <span class="journey-rider" style="left:${journeyPercent}%" aria-hidden="true">🛵</span>
        </div>
        <ol class="journey-steps">
          ${JOURNEY_STEPS.map((step, i) => `
            <li class="journey-step ${i < journeyIndex ? "done" : i === journeyIndex ? "current" : ""}">
              <span class="journey-icon" aria-hidden="true">${step.icon}</span>
              <span>${esc(step.label)}</span>
            </li>`).join("")}
        </ol>
       </div>`;
  const history = (order.status_history || []).map((entry) => {
    if (typeof entry === "string") return `<li>${esc(orderStatusLabel(entry))}</li>`;
    const when = entry.at || entry.created_at || entry.timestamp;
    return `<li>${esc(orderStatusLabel(entry.status || ""))}${when ? ` — ${esc((toDate(when) || new Date()).toLocaleTimeString("en-IN"))}` : ""}</li>`;
  }).join("");
  detail.innerHTML = `
    <div class="panel-head">
      <h3>Delivery updates for order ${esc(order.id)}</h3>
      <button class="btn btn-secondary btn-small" type="button" data-action="stop-tracking">Stop automatic updates</button>
    </div>
    <p><strong>${restaurantCountOf(order, sourceGroups(order)) > 1
      ? `Food from ${restaurantCountOf(order, sourceGroups(order))} restaurants, as separate parcels with free delivery from each`
      : esc(order.restaurant_name || "")}</strong> · Grand total ${money(order.total)}
      ${overallEtaOf(order, sourceGroups(order)) != null ? `· everything by about ${esc(overallEtaOf(order, sourceGroups(order)))} minutes` : ""}</p>
    <p class="status status-${esc(order.status)}">${esc(orderStatusLabel(order.status))}</p>
    ${progress}
    ${groupedOrderHtml(order)}
    ${history ? `<ul class="history">${history}</ul>` : ""}
    ${liveNote ? `<p class="muted small" role="status">${esc(liveNote)}</p>` : ""}
    ${canCancel(order)
      ? `<button class="btn btn-secondary btn-small" type="button" data-action="cancel-order" data-id="${esc(order.id)}">Cancel this order</button>`
      : ""}`;
}
function stopTracking() {
  if (state.trackingAbort) state.trackingAbort.abort();
  state.trackingAbort = null;
  state.trackedOrderId = "";
}
async function trackOrder(orderId) {
  stopTracking();
  state.trackedOrderId = orderId;
  const controller = new AbortController();
  state.trackingAbort = controller;
  try {
    const order = await api(`/api/orders/${encodeURIComponent(orderId)}`);
    renderOrderDetail(order, "Connecting so updates appear automatically…");
    if (["DELIVERED", "CANCELLED"].includes(order.status)) return;
    const response = await fetch(`/api/orders/${encodeURIComponent(orderId)}/events`, {
      headers: {
        Accept: "text/event-stream",
        ...(state.token ? { Authorization: `Bearer ${state.token}` } : {}),
      },
      signal: controller.signal,
    });
    await readSse(response, (event) => {
      const updated = event.order || (event.status ? { ...order, status: event.status } : null);
      if (!updated) return;
      renderOrderDetail(updated, "Automatic updates are on — you do not need to refresh this page.");
      const idx = state.orders.findIndex((o) => o.id === updated.id);
      if (idx !== -1) { state.orders[idx] = { ...state.orders[idx], ...updated }; renderOrders(); }
      if (["DELIVERED", "CANCELLED"].includes(updated.status)) {
        toast(`Order ${updated.id}: ${orderStatusLabel(updated.status)}.`);
        loadOrders();
      }
    });
  } catch (err) {
    if (err.name === "AbortError") return;
    const detail = $("order-detail");
    detail.hidden = false;
    detail.innerHTML = `<div class="empty">⚠️ Automatic delivery updates are unavailable right now: ${esc(err.message)}<br>
      <button class="btn btn-secondary btn-small" type="button" data-action="track-order" data-id="${esc(orderId)}">Try automatic updates again</button>
      <button class="btn btn-secondary btn-small" type="button" data-action="retry-orders">Check orders again</button></div>`;
  } finally {
    if (state.trackingAbort === controller) state.trackingAbort = null;
  }
}
async function cancelOrder(orderId, button) {
  if (!window.confirm("Are you sure you want to cancel this order? The restaurant will not deliver this food.")) return;
  try {
    const order = await withBusy(button, "Cancelling your order…", () =>
      api(`/api/orders/${encodeURIComponent(orderId)}/cancel`, { method: "POST", body: {} }));
    toast(`Order ${orderId} has been cancelled.`);
    if (state.trackedOrderId === orderId) { stopTracking(); renderOrderDetail(order, ""); }
    await loadOrders();
  } catch (err) { toast(err.message, true); }
}

/* ---------------- Genie chat (streaming + tool trace) ---------------- */
function scrollChat() {
  const box = $("chat-messages");
  box.scrollTop = box.scrollHeight;
}
function addMessage(role, text) {
  const el = document.createElement("div");
  el.className = `msg ${role === "user" ? "msg-user" : "msg-genie"}`;
  el.innerHTML = `<span class="who">${role === "user" ? "You" : "🧞 Genie"}</span><span class="msg-text"></span>`;
  el.querySelector(".msg-text").textContent = text || "";
  $("chat-messages").appendChild(el);
  scrollChat();
  return el;
}
function renderQuickReplies(bubble, replies) {
  const clean = (Array.isArray(replies) ? replies : [])
    .filter((reply) => typeof reply === "string" && reply.trim()).slice(0, 6);
  if (!clean.length || !bubble) return;
  bubble.querySelectorAll(".quick-replies").forEach((el) => el.remove());
  const box = document.createElement("div");
  box.className = "quick-replies";
  box.setAttribute("aria-label", "Quick replies — tap one to send it to Genie");
  clean.forEach((reply) => {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "chip quick-reply";
    chip.textContent = reply;
    chip.addEventListener("click", () => sendChat(reply));
    box.appendChild(chip);
  });
  bubble.appendChild(box);
  scrollChat();
}
function appendGenieMessage(text, quickReplies) {
  const bubble = addMessage("genie", text);
  renderQuickReplies(bubble, quickReplies);
  return bubble;
}
function ensureWelcomeMessage() {
  if ($("chat-messages").children.length) return;
  const name = state.user && state.user.name ? ` ${state.user.name.split(" ")[0]}` : "";
  appendGenieMessage(`Namaste${name}! What are you in the mood for today? `
    + `I will show you 3 related options, warn you clearly if a dish does not match your food choices (you decide), you can add more than one dish — even from different restaurants — and I will ask about extras like cheese or paneer on main dishes. `
    + `I never remove food from your cart without your permission, and I only order after you check the total and say yes. `
    + `Try: “spicy food under ₹300” or “build my meal in my budget of ₹500”.`);
}
function clearChat() {
  if (state.streaming) { toast("Please wait for Genie to finish this reply first.", true); return; }
  state.sessionId = "";
  localStorage.removeItem(SESSION_KEY);
  $("chat-messages").innerHTML = "";
  ensureWelcomeMessage();
  $("chat-input").focus();
}
function setChatBusy(busy) {
  state.streaming = busy;
  $("chat-send").disabled = busy;
  $("chat-send").textContent = busy ? "Genie is checking…" : "Ask Genie";
  document.querySelectorAll(".chip, .suggestion-card").forEach((el) => { el.disabled = busy; });
}
async function sendChat(message) {
  const text = String(message || "").trim();
  if (!text || state.streaming) return;
  addMessage("user", text);
  $("chat-input").value = "";
  setChatBusy(true);
  const bubble = addMessage("genie", "");
  const textEl = bubble.querySelector(".msg-text");
  textEl.innerHTML = `<span class="typing">Genie is looking for safe food for you…</span>`;
  const trace = document.createElement("div");
  trace.className = "tool-trace";
  trace.setAttribute("aria-label", "What Genie checked for you");
  bubble.appendChild(trace);
  let reply = "";
  let sawDone = false;
  let quickReplies = [];
  const toolRows = new Map();
  const renderTool = (event) => {
    const key = event.name || "tool";
    let row = toolRows.get(key);
    if (!row || event.status === "running" || event.status === "started") {
      row = document.createElement("div");
      row.className = "tool-call";
      trace.appendChild(row);
      toolRows.set(key, row);
    }
    const status = event.status || "done";
    const statusLabel = { running: "checking now", started: "checking now", done: "done", ok: "done", success: "done", error: "could not finish", failed: "could not finish" }[status] || status;
    row.innerHTML = `<span class="tool-name">${esc(TOOL_LABELS[key] || titleCase(key))}</span>
      <span class="tool-status-${esc(status)}">${esc(statusLabel)}</span>
      ${event.summary ? `<span>${esc(event.summary)}</span>` : ""}`;
    scrollChat();
  };
  try {
    await streamPost("/api/agent/chat/stream",
      state.sessionId ? { message: text, session_id: state.sessionId } : { message: text },
      (event) => {
        const eventQuickReplies = event.quick_replies
          || (event.data && event.data.quick_replies)
          || (event.reply && typeof event.reply === "object" ? event.reply.quick_replies : null);
        if (Array.isArray(eventQuickReplies) && eventQuickReplies.length) {
          quickReplies = eventQuickReplies;
        }
        if (event.type === "token") {
          reply += event.text || "";
          textEl.textContent = reply;
          scrollChat();
        } else if (event.type === "tool") {
          renderTool(event);
        } else if (event.type === "cart" && event.cart) {
          state.cart = event.cart;
          state.preview = null;
          renderCart();
        } else if (event.type === "order" && event.order) {
          loadOrders();
          if (event.order.id) trackOrder(event.order.id);
        } else if (event.type === "done") {
          sawDone = true;
          if (event.session_id) {
            state.sessionId = event.session_id;
            localStorage.setItem(SESSION_KEY, state.sessionId);
          }
          if (event.reply) { reply = event.reply; textEl.textContent = reply; }
          if (!reply) textEl.textContent = "Done — please check your food cart.";
          scrollChat();
        } else if (event.type === "error") {
          throw new Error(event.message || "Genie hit an error.");
        }
      });
    if (!sawDone && !reply) textEl.textContent = "Genie finished without a reply. Please check your food cart, or ask again.";
    if (!trace.children.length) trace.remove();
    renderQuickReplies(bubble, quickReplies);
    speakReply(reply);
    /* Agent actions may have changed the cart even without a cart event. */
    loadCart();
  } catch (err) {
    bubble.classList.add("msg-error");
    textEl.textContent = `⚠️ ${err.message} Your cart has not changed unless Genie clearly said so above. You can ask again, or choose food yourself from the restaurant list.`;
    if (!trace.children.length) trace.remove();
  } finally {
    setChatBusy(false);
    $("chat-input").focus();
  }
}

/* ---------------- suggestions ---------------- */
async function loadSuggestions() {
  const box = $("suggestions");
  try {
    const data = await api("/api/suggestions");
    const suggestions = data.suggestions || [];
    box.innerHTML = suggestions.map((s) => `
      <button class="suggestion-card" type="button" data-action="suggestion" data-prompt="${esc(s.prompt)}">
        <strong>${esc(s.title)}</strong>
        ${s.reason ? `<span>${esc(s.reason)}</span>` : ""}
      </button>`).join("");
  } catch {
    /* Suggestions are a bonus surface; quick chips still work without them. */
    box.innerHTML = "";
  }
}

/* ---------------- voice in / out ---------------- */
function speakReply(text) {
  if (!$("voice-reply").checked || !text || !("speechSynthesis" in window)) return;
  const clean = text.replace(/[*_#`>]/g, "").slice(0, 600);
  window.speechSynthesis.cancel();
  const utterance = new SpeechSynthesisUtterance(clean);
  utterance.lang = "en-IN";
  window.speechSynthesis.speak(utterance);
}
let recognition = null;
function toggleVoiceInput() {
  const button = $("voice-input");
  const status = $("voice-status");
  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SpeechRecognition) {
    status.textContent = "Speaking to Genie is not supported in this browser. Typing works, and Hinglish is fine too.";
    toast("Speaking to Genie is not supported in this browser.", true);
    return;
  }
  if (recognition) { recognition.stop(); return; }
  recognition = new SpeechRecognition();
  recognition.lang = "en-IN";
  recognition.interimResults = true;
  recognition.continuous = false;
  button.classList.add("is-listening");
  button.textContent = "⏹ Stop";
  status.textContent = "Listening… speak now (English or Hinglish).";
  recognition.onresult = (event) => {
    let transcript = "";
    for (const result of event.results) transcript += result[0].transcript;
    $("chat-input").value = transcript;
  };
  recognition.onerror = (event) => {
    status.textContent = `Voice input error: ${event.error}. You can type instead.`;
  };
  recognition.onend = () => {
    recognition = null;
    button.classList.remove("is-listening");
    button.textContent = "🎤 Speak";
    if ($("chat-input").value.trim()) {
      status.textContent = "I heard you — please check the words, then tap “Ask Genie”.";
      $("chat-input").focus();
    } else if (!status.textContent.startsWith("Voice input error")) {
      status.textContent = "";
    }
  };
  try { recognition.start(); }
  catch { status.textContent = "Could not start the microphone. Check browser permission, or type instead."; }
}

/* ---------------- modals ---------------- */
function openModal(id) {
  state.lastFocus = document.activeElement;
  $(id).hidden = false;
  const first = $(id).querySelector("input, select, textarea, button:not([data-close])");
  if (first) first.focus();
}
function closeModal(id) {
  if (id === "override-modal") settleOverride(false);
  $(id).hidden = true;
  if (state.lastFocus && state.lastFocus.focus) state.lastFocus.focus();
}

/* ---------------- profile ---------------- */
async function openProfile() {
  clearError($("profile-error"));
  openModal("profile-modal");
  try {
    const user = await api("/api/profile");
    state.user = user;
    renderUserChip();
    $("profile-name").value = user.name || "";
    $("profile-address").value = user.address || "";
    $("profile-city").value = user.city || CITIES[0];
    $("profile-diet").value = user.diet || "veg";
    $("profile-budget").value = user.budget ?? "";
    $("profile-lat").value = user.lat ?? "";
    $("profile-lng").value = user.lng ?? "";
    setCheckedAllergens("profile-allergens", user.allergens || []);
  } catch (err) { showError($("profile-error"), err); }
}
async function saveProfile(event) {
  event.preventDefault();
  clearError($("profile-error"));
  const body = {
    name: $("profile-name").value.trim(),
    address: $("profile-address").value.trim(),
    city: $("profile-city").value,
    diet: $("profile-diet").value,
    allergens: checkedAllergens("profile-allergens"),
    budget: numberOrNull($("profile-budget").value),
    lat: numberOrNull($("profile-lat").value),
    lng: numberOrNull($("profile-lng").value),
  };
  try {
    const user = await withBusy($("profile-save"), "Saving…", () =>
      api("/api/profile", { method: "PATCH", body }));
    state.user = user && user.id ? user : { ...state.user, ...body };
    renderUserChip();
    closeModal("profile-modal");
    toast("Your food preferences are saved. Genie will use them for every safety check.");
    /* Safe-dish counts and menu safety depend on the profile, so cached
       menus are dropped and any open menu is reloaded with new warnings. */
    state.menuCache.clear();
    loadRestaurants().then(() => {
      state.expandedMenus.forEach((restaurantId) => loadInlineMenu(restaurantId, true));
    });
  } catch (err) { showError($("profile-error"), err); }
}

/* ---------------- group orders ---------------- */
function groupShareLink(code) {
  return `${location.origin}${location.pathname}?group=${encodeURIComponent(code)}`;
}
function groupGuestName() {
  return ($("group-guest-name").value || $("group-vote-name").value || "").trim()
    || (state.user && state.user.name) || "Guest";
}
function renderGroup(group) {
  state.group = group;
  const code = group.code || "";
  $("group-detail").hidden = false;
  $("group-detail-title").textContent = `${group.name || "Shared order"} · code to share: ${code}`;
  $("group-share-link").value = groupShareLink(code);
  $("group-code-input").value = code;
  const myName = groupGuestName();
  const voteOptions = group.vote_options || [];
  $("group-votes").innerHTML = voteOptions.length ? voteOptions.map((option) => {
    const iVoted = (option.voters || []).includes(myName);
    const voteWarning = option.safe_for_user === false
      ? ((option.safety_reasons || []).join("; ") || "This dish does not match your saved food choices.")
      : "";
    const voteClosed = option.restaurant_open === false || option.is_open === false;
    return `
    <div class="group-line vote-line">
      <div>
        <strong>${esc(option.name || option.dish_id)}</strong>
        ${voteWarning ? `<p class="override-warning">⚠️ ${esc(voteWarning)} You can still vote, and add it after confirming.</p>` : ""}
        ${voteClosed ? `<p class="override-warning">🔒 Closed — cannot order now. You can still vote for it.</p>` : ""}
        <div class="meta">${esc(option.restaurant_name || "")} · dish code ${esc(option.dish_id)}
          · ${esc(option.vote_count || 0)} vote${(option.vote_count || 0) === 1 ? "" : "s"}
          ${(option.voters || []).length ? `from ${esc(option.voters.join(", "))}` : ""}
          ${option.already_added ? "· already in the shared order" : ""}</div>
      </div>
      <span class="price">${option.unit_price != null ? money(option.unit_price) : ""}</span>
      <span class="btn-row">
        ${iVoted
          ? `<button class="btn btn-secondary btn-small" type="button" data-action="remove-vote" data-id="${esc(option.dish_id)}">Remove my vote</button>`
          : `<button class="btn btn-secondary btn-small" type="button" data-action="vote-group" data-id="${esc(option.dish_id)}">Vote</button>`}
        <button class="btn btn-primary btn-small" type="button" data-action="add-voted-dish" data-id="${esc(option.dish_id)}"
          ${voteClosed ? 'disabled title="Closed — cannot order now"' : ""}>${voteClosed ? "Closed — cannot order now" : "Add to shared order"}</button>
      </span>
    </div>`;
  }).join("")
    : `<div class="empty"><strong>No votes yet.</strong><br>Vote for a dish using its dish code below, or tap “Vote with friends” beside any dish on a menu.</div>`;
  const items = group.items || [];
  const groupItemHtml = (item) => `
    <div class="group-line">
      <div><strong>${esc(item.quantity ?? 1)} × ${esc(item.name || item.dish_id)}</strong>
        ${overrideWarningHtml(item)}
        <div class="meta">${item.guest_name ? `added by ${esc(item.guest_name)}` : ""}${item.dish_id ? ` · dish code ${esc(item.dish_id)}` : ""}
          ${item.restaurant_name ? ` · from ${esc(item.restaurant_name)}` : ""}
          ${item.vote_count ? ` · ${esc(item.vote_count)} vote${item.vote_count === 1 ? "" : "s"}` : ""}</div>
      </div>
      ${item.line_total != null ? `<span class="price">${money(item.line_total)}</span>`
        : item.unit_price != null ? `<span class="price">${money(item.unit_price * (item.quantity || 1))}</span>` : ""}
      <button class="btn btn-secondary btn-small" type="button" data-action="vote-group" data-id="${esc(item.dish_id)}">Vote for this</button>
    </div>`;
  const itemGroups = sourceGroups(group);
  const groupCount = restaurantCountOf(group, itemGroups);
  $("group-items").innerHTML = items.length
    ? (groupCount > 1 || (Array.isArray(group.groups) && group.groups.length)
      ? itemGroups.map((restaurantGroup) => `
        <section class="restaurant-group" aria-label="Food from ${esc(restaurantGroup.restaurant_name)}">
          ${groupHeadingHtml(restaurantGroup, groupCount)}
          ${restaurantGroup.items.map(groupItemHtml).join("")}
          <div class="preview-row"><span>Food from ${esc(restaurantGroup.restaurant_name)}</span><span>${money(restaurantGroup.subtotal)}</span></div>
          <div class="preview-row"><span>Delivery from ${esc(restaurantGroup.restaurant_name)}</span><span>${deliveryFeeText(restaurantGroup.delivery_fee)}</span></div>
        </section>`).join("")
      : items.map(groupItemHtml).join(""))
    : `<div class="empty"><strong>No dishes added yet.</strong><br>Send the link to friends, add a dish using its dish code below, or use “Add to friends’ order” beside any dish.</div>`;
  const members = group.members && group.members.length
    ? ` · People in this shared order: ${group.members.map((m) => esc(typeof m === "string" ? m : (m.name || m.guest_name || ""))).filter(Boolean).join(", ")}`
    : "";
  $("group-total").textContent = `Total for everyone’s food: ${money(group.total)}${members}`;
  const split = group.split || {};
  const perPerson = split.per_person || [];
  $("group-split").innerHTML = perPerson.length ? `
    <h3>Split the bill</h3>
    ${perPerson.map((person) => `
      <div class="preview-row"><span>${esc(person.name)} (${esc(person.item_count)} item${person.item_count === 1 ? "" : "s"})</span><span>${money(person.total)}</span></div>`).join("")}
    <p class="muted small">Pay for your own dishes above, or split equally:
      <strong>${money(split.equal_share)} each</strong> for ${esc(split.member_count)} ${split.member_count === 1 ? "person" : "people"}.</p>`
    : `<h3>Split the bill</h3><p class="muted small">Once friends add dishes, you will see exactly how much each person pays, plus an equal split.</p>`;
  if (state.pendingGroupDishId) {
    $("group-dish-id").value = state.pendingGroupDishId;
    $("group-vote-dish-id").value = state.pendingGroupDishId;
    state.pendingGroupDishId = "";
  }
}
async function voteForGroupDish(dishId, button) {
  if (!state.group || !state.group.code) {
    state.pendingGroupDishId = dishId;
    openModal("group-modal");
    $("group-vote-dish-id").value = dishId;
    toast("Start or join a shared order first — we have filled in the dish code for voting.");
    return;
  }
  clearError($("group-error"));
  try {
    const group = await withBusy(button, "Voting…", () =>
      api(`/api/groups/${encodeURIComponent(state.group.code)}/votes`, {
        method: "POST",
        body: { dish_id: dishId, guest_name: groupGuestName() },
      }));
    renderGroup(group.group || group);
    toast("Vote counted. Friends can see the vote total now.");
  } catch (err) {
    if (!$("group-modal").hidden) showError($("group-error"), err);
    else toast(err.message, true);
  }
}
async function removeGroupVote(dishId, button) {
  if (!state.group || !state.group.code) return;
  clearError($("group-error"));
  try {
    const group = await withBusy(button, "Removing vote…", () =>
      api(`/api/groups/${encodeURIComponent(state.group.code)}/votes`, {
        method: "DELETE",
        body: { dish_id: dishId, guest_name: groupGuestName() },
      }));
    renderGroup(group.group || group);
    toast("Your vote was removed.");
  } catch (err) { showError($("group-error"), err); }
}
async function loadGroup(code) {
  clearError($("group-error"));
  const group = await api(`/api/groups/${encodeURIComponent(code)}`);
  renderGroup(group.group || group);
  return group;
}
async function createGroup(event) {
  event.preventDefault();
  clearError($("group-error"));
  const name = $("group-name").value.trim();
  if (!name) { showError($("group-error"), new Error("Please give this shared order a name first.")); return; }
  try {
    const data = await withBusy($("group-create"), "Starting shared order…", () =>
      api("/api/groups", { method: "POST", body: { name } }));
    renderGroup(data.group || { code: data.code, name, items: [], total: 0 });
    toast("Your shared order is ready — copy the link and send it to your friends.");
  } catch (err) { showError($("group-error"), err); }
}
async function joinGroup(event) {
  event.preventDefault();
  const code = $("group-code-input").value.trim();
  if (!code) { showError($("group-error"), new Error("Please enter the code your friend gave you.")); return; }
  try {
    await withBusy($("group-join"), "Opening shared order…", () => loadGroup(code));
    toast(`Opened the shared order with code ${code}.`);
  } catch (err) { showError($("group-error"), err); }
}
async function addToGroup(dishId, quantity, guestName, button) {
  if (!state.group || !state.group.code) {
    state.pendingGroupDishId = dishId;
    openModal("group-modal");
    $("group-dish-id").value = dishId;
    toast("Start or join a shared order first — we have filled in the dish code for you.");
    return;
  }
  clearError($("group-error"));
  const dish = findDish(dishId);
  const voteOption = ((state.group && state.group.vote_options) || [])
    .find((option) => option.dish_id === dishId);
  const warning = dishWarningText(dish)
    || (voteOption && voteOption.safe_for_user === false
      ? ((voteOption.safety_reasons || []).join("; ")
        || "This dish does not match your saved food choices.")
      : "");
  let confirmed = false;
  if (warning) {
    confirmed = await confirmOverride(warning);
    if (!confirmed) { toast("Nothing was added to the shared order."); return; }
  }
  const attempt = () => withBusy(button, "Adding…", () =>
    api(`/api/groups/${encodeURIComponent(state.group.code)}/items`, {
      method: "POST",
      body: { dish_id: dishId, quantity: quantity || 1,
        guest_name: guestName || (state.user && state.user.name) || "Guest",
        ...(confirmed ? { confirm_override: true } : {}) },
    }));
  try {
    const group = await attempt();
    renderGroup(group.group || group);
    toast(confirmed
      ? "Added to your friends’ shared order, as you confirmed."
      : "Added to your friends’ shared order.");
  } catch (err) {
    if (/closed/i.test(err.message || "")) {
      toast("Closed — cannot order now. Please choose an open restaurant.", true);
      return;
    }
    if (!confirmed && (isGuardrailError(err)
        || /does not match|doesn't match|allergen|contains/i.test(err.message || ""))) {
      confirmed = await confirmOverride(err.message);
      if (!confirmed) { toast("Nothing was added to the shared order."); return; }
      try {
        const group = await attempt();
        renderGroup(group.group || group);
        toast("Added to your friends’ shared order, as you confirmed.");
      } catch (err2) { toast(err2.message, true); }
      return;
    }
    if (!$("group-modal").hidden) showError($("group-error"), err);
    else toast(err.message, true);
  }
}
async function copyGroupLink() {
  const link = $("group-share-link").value;
  try {
    await navigator.clipboard.writeText(link);
    toast("Link copied — now send it to your friends.");
  } catch {
    $("group-share-link").select();
    document.execCommand("copy");
    toast("Link selected — press Ctrl/Cmd+C if it did not copy automatically.");
  }
}

/* ---------------- event wiring ---------------- */
function wireEvents() {
  $("tab-login").addEventListener("click", () => setAuthTab("login"));
  $("tab-signup").addEventListener("click", () => setAuthTab("signup"));
  $("login-form").addEventListener("submit", onLogin);
  $("signup-form").addEventListener("submit", onSignup);
  $("logout").addEventListener("click", onLogout);
  $("open-profile").addEventListener("click", openProfile);
  $("profile-form").addEventListener("submit", saveProfile);
  $("open-group").addEventListener("click", () => openModal("group-modal"));
  $("location-chip").addEventListener("click", openProfile);
  document.querySelectorAll("[data-mood-prompt]").forEach((button) => {
    button.addEventListener("click", () => {
      $("chat-title").scrollIntoView({ behavior: "smooth", block: "start" });
      sendChat(button.dataset.moodPrompt);
    });
  });
  $("budget-meal-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const amount = Number($("budget-meal-amount").value)
      || (state.user && Number(state.user.budget)) || 500;
    if (!amount || amount < 150) {
      toast("Please enter a meal budget of at least ₹150.", true);
      $("budget-meal-amount").focus();
      return;
    }
    $("chat-title").scrollIntoView({ behavior: "smooth", block: "start" });
    sendChat(`Build my meal in my budget of ₹${Math.round(amount)}`);
  });
  $("sticky-cart-checkout").addEventListener("click", previewOrder);
  $("bottom-nav-group").addEventListener("click", () => openModal("group-modal"));
  document.querySelectorAll("[data-scroll]").forEach((button) => {
    button.addEventListener("click", () => {
      const target = $(button.dataset.scroll);
      if (target) target.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  });

  $("restaurant-filters").addEventListener("submit", (event) => {
    event.preventDefault();
    withBusy($("filter-apply"), "Finding restaurants…", loadRestaurants);
  });
  /* Choices update automatically. Text/number boxes wait briefly so we
     do not search again for every keystroke. */
  let filterTimer = null;
  const scheduleRestaurantLoad = () => {
    updateFilterSummary();
    clearTimeout(filterTimer);
    filterTimer = setTimeout(loadRestaurants, 350);
  };
  ["filter-query", "filter-max-price", "filter-max-eta"].forEach((id) => {
    $(id).addEventListener("input", scheduleRestaurantLoad);
  });
  ["filter-cuisine", "filter-min-rating", "filter-veg-only"].forEach((id) => {
    $(id).addEventListener("change", scheduleRestaurantLoad);
  });
  $("filter-city").addEventListener("change", () => {
    updateCuisineOptions();
    renderPopularFoods();
    scheduleRestaurantLoad();
  });
  $("filter-sort").addEventListener("change", () => {
    state.restaurants = sortRestaurants(state.restaurants);
    renderRestaurants();
    updateFilterSummary();
  });
  $("filter-clear").addEventListener("click", clearRestaurantFilters);
  document.querySelectorAll("[data-quick]").forEach((button) => {
    button.addEventListener("click", () => applyQuickChoice(button.dataset.quick));
  });
  $("saved-only").addEventListener("click", () => {
    state.savedOnly = !state.savedOnly;
    updateSavedButton();
    loadRestaurants();
  });
  $("override-add-anyway").addEventListener("click", () => {
    const resolve = state.pendingOverrideResolve;
    state.pendingOverrideResolve = null;
    $("override-modal").hidden = true;
    if (state.lastFocus && state.lastFocus.focus) state.lastFocus.focus();
    if (resolve) resolve(true);
  });
  $("override-cancel").addEventListener("click", () => closeModal("override-modal"));
  $("hero-search-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const food = $("hero-search-input").value.trim();
    if (!food) { $("hero-search-input").focus(); return; }
    searchForFood(food);
  });

  $("chat-form").addEventListener("submit", (event) => {
    event.preventDefault();
    sendChat($("chat-input").value);
  });
  $("chat-input").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      sendChat($("chat-input").value);
    }
  });
  $("chat-clear").addEventListener("click", clearChat);
  $("voice-input").addEventListener("click", toggleVoiceInput);
  $("voice-reply").addEventListener("change", (event) => {
    localStorage.setItem(VOICE_KEY, event.target.checked ? "1" : "0");
    if (!event.target.checked && "speechSynthesis" in window) window.speechSynthesis.cancel();
    toast(event.target.checked ? "Genie will read replies aloud." : "Genie will not read replies aloud.");
  });
  document.querySelectorAll(".chip[data-prompt]").forEach((chip) => {
    chip.addEventListener("click", () => sendChat(chip.dataset.prompt));
  });

  $("cart-refresh").addEventListener("click", () =>
    withBusy($("cart-refresh"), "Checking cart…", loadCart));
  $("cart-clear").addEventListener("click", () =>
    cartMutation($("cart-clear"), "Clearing…",
      () => api("/api/cart", { method: "DELETE" }), "All food removed from your cart."));
  $("cart-preview").addEventListener("click", previewOrder);
  $("preview-place").addEventListener("click", placeOrder);
  $("preview-cancel").addEventListener("click", () => closeModal("preview-modal"));
  $("high-value-confirm").addEventListener("change", updatePlaceButton);
  $("orders-refresh").addEventListener("click", () =>
    withBusy($("orders-refresh"), "Checking orders…", loadOrders));

  $("group-create-form").addEventListener("submit", createGroup);
  $("group-join-form").addEventListener("submit", joinGroup);
  $("group-copy").addEventListener("click", copyGroupLink);
  $("group-refresh").addEventListener("click", () => {
    if (state.group && state.group.code) {
      withBusy($("group-refresh"), "Checking for new dishes…", () => loadGroup(state.group.code))
        .catch((err) => showError($("group-error"), err));
    }
  });
  $("group-vote-form").addEventListener("submit", (event) => {
    event.preventDefault();
    voteForGroupDish($("group-vote-dish-id").value.trim(), $("group-vote-submit"));
  });
  $("group-add-form").addEventListener("submit", (event) => {
    event.preventDefault();
    addToGroup(
      $("group-dish-id").value.trim(),
      Math.max(1, Number($("group-quantity").value) || 1),
      $("group-guest-name").value.trim(),
      $("group-add"),
    );
  });

  document.querySelectorAll("[data-close]").forEach((button) => {
    button.addEventListener("click", () => closeModal(button.dataset.close));
  });
  document.querySelectorAll(".modal-backdrop").forEach((backdrop) => {
    backdrop.addEventListener("click", (event) => {
      if (event.target === backdrop) closeModal(backdrop.id);
    });
  });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    document.querySelectorAll(".modal-backdrop:not([hidden])")
      .forEach((modal) => closeModal(modal.id));
  });

  /* Delegated buttons rendered inside lists. */
  document.addEventListener("click", (event) => {
    const button = event.target.closest("[data-action]");
    if (!button || button.disabled) return;
    const { action, id, prompt, food, city, lineKey, extra } = button.dataset;
    if (action === "popular-food") searchForFood(food, city);
    else if (action === "menu-jump") {
      const scope = button.closest(".inline-menu") || document;
      const target = [...scope.querySelectorAll(".dish-card")]
        .find((card) => card.dataset.base === String(food || "").toLowerCase());
      if (target) {
        target.scrollIntoView({ behavior: "smooth", block: "center" });
        target.classList.remove("dish-highlight");
        void target.offsetWidth;
        target.classList.add("dish-highlight");
      }
    }
    else if (action === "toggle-menu") toggleMenu(id);
    else if (action === "toggle-favourite") toggleFavourite(id, button);
    else if (action === "relax-filters") relaxRestaurantFilters();
    else if (action === "clear-filters") clearRestaurantFilters();
    else if (action === "show-all-restaurants") clearRestaurantFilters();
    else if (action === "add-to-cart") addToCart(id, button);
    else if (action === "add-to-group") addToGroup(id, 1, "", button);
    else if (action === "vote-dish" || action === "vote-group") voteForGroupDish(id, button);
    else if (action === "remove-vote") removeGroupVote(id, button);
    else if (action === "add-voted-dish") addToGroup(id, 1, groupGuestName(), button);
    else if (action === "remove-extra") removeExtra(id, lineKey, extra, button);
    else if (action === "qty-plus") changeQuantity(id, 1, button, lineKey);
    else if (action === "qty-minus") changeQuantity(id, -1, button, lineKey);
    else if (action === "remove-item") {
      cartMutation(button, "…",
        () => api(`/api/cart/items/${encodeURIComponent(id)}?line_key=${encodeURIComponent(lineKey || id)}`,
          { method: "DELETE" }), "Removed from your cart.");
    } else if (action === "track-order") trackOrder(id);
    else if (action === "cancel-order") cancelOrder(id, button);
    else if (action === "stop-tracking") { stopTracking(); $("order-detail").hidden = true; }
    else if (action === "suggestion") sendChat(prompt);
    else if (action === "retry-restaurants") loadRestaurants();
    else if (action === "retry-menu") loadInlineMenu(id, true);
    else if (action === "retry-cart") loadCart();
    else if (action === "retry-orders") loadOrders();
  });
}

/* ---------------- init ---------------- */
async function init() {
  fillCitySelect($("signup-city"), false);
  fillCitySelect($("profile-city"), false);
  fillCitySelect($("filter-city"), true);
  updateCuisineOptions();
  renderPopularFoods();
  loadFavourites();
  allergenCheckboxes("signup-allergens", "signup-allergen");
  allergenCheckboxes("profile-allergens", "profile-allergen");
  $("voice-reply").checked = localStorage.getItem(VOICE_KEY) === "1";
  if (!window.SpeechRecognition && !window.webkitSpeechRecognition) {
    $("voice-status").textContent = "Speaking to Genie is not supported in this browser. Typing works fully, including Hinglish.";
  }
  wireEvents();
  if (!state.token) { showAuth(); return; }
  try {
    state.user = await api("/api/profile");
    await enterApp();
  } catch (err) {
    if (state.token) { applySession("", null); showAuth(err.message); }
  }
}
document.addEventListener("DOMContentLoaded", init);
