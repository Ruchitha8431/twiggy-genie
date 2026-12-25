# Walkthrough prep — Twiggy Genie

Final score is 50% project + 50% AI walkthrough, so be ready to demo live
and explain *why* each decision was made. Practise this once out loud.

## Before the walkthrough

1. Start the app: `./run.sh` (Mac/Linux) or `run.bat` (Windows), open
   <http://127.0.0.1:8000>. For a faster order simulator, set
   `ORDER_STEP_SECONDS=5` before starting.
2. Have MCP Inspector ready: `npx @modelcontextprotocol/inspector`.
3. Get a test token:
   `curl -X POST http://127.0.0.1:8000/api/eval/token -H 'Content-Type: application/json' -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'`
4. Keep `README.md` (eval table) and `ARCHITECTURE.md` open in tabs.

## 5-minute demo script

1. **The problem (30s).** "Users should be able to order from any AI
   assistant safely. I built the commerce backend, the MCP server, and
   Genie, Twiggy's own agent — all sharing one guarded core, so safety
   rules can't be bypassed by choosing a different client."
2. **Realistic app + mood finder (60s).** Point at the warm food hero
   (original SVG illustration, no external images), location header,
   “What are you in the mood for?”, food tiles, and restaurant cards with
   visual food panels, rating, delivery time and popular dishes. Tap
   **Dosa** for food-first discovery: cards say “Serves: Masala Dosa …”,
   so nobody must know a restaurant name first. Tap the **arrow on a
   restaurant card**: its menu opens **right there under the card** (tap
   again to close; no scrolling to the bottom). **No filters inside the
   menu** — all dishes appear immediately, popular first, with quantity
   controls and extras tick-boxes. In Bengaluru,
   Biryani is not offered because that city has no biryani dish in the
   dataset — searching “biryani” honestly says so instead of returning a
   desserts place with Biryani in its name.
3. **Genie conversation (90s).** Sign up as veg + peanut allergy,
   Bengaluru. Tap **🌶 Spicy** (or ask *"order something spicy under 300
   that arrives in 30 minutes, no peanuts, I am vegetarian"*). Genie
   shows **three related options** with price, time, rating and why each
   fits — and adds nothing until you choose. Reply **1**. Genie asks
   about **smart extras** with prices (cheese +₹40, paneer +₹60,
   vegetables +₹25); say *"extra cheese"*. Then ask the listening test:
   *"im asking can i order from diffrent restaurants"* — Genie answers
   **yes** directly (it understands the spelling mistake), then add a
   dish from a second restaurant: the first dish stays, and the cart is
   **grouped by restaurant** with separate parcels and free delivery
   from each. Try a follow-up like *"cheaper"* or *"compare 1 and 2"*
   and tap a quick-reply chip. Say *"checkout"*, check the preview, then *"yes"* and watch the
   **animated delivery journey**: Order confirmed → Restaurant is
   cooking → Rider picked it up → On the way → Delivered.
4. **Warn, don't trap (60s).** Genie never removes food without
   permission and only recommends safe dishes. As a veg user, open a menu
   with an egg brownie: the button works, but first shows a clear
   warning with **“Add anyway”** — your choice, and the warning stays
   flagged in cart/preview/order. In chat, *"I want prawn curry"* as a
   shellfish-allergic user gets a plain warning and "Add anyway?" — say
   no and nothing is added. "Guardrails are in `app/core.py`, not a
   prompt: without explicit `confirm_override` the add is refused on
   every surface, including MCP. Genie protects by default; an adult
   user can explicitly override after a warning. Closed restaurants
   still cannot take orders at all."
5. **Budget meal + friends (45s).** *"Build my meal in my budget of
   ₹500"* → main + side/dessert combos within budget (combos may span restaurants). Open “Order together with friends”: vote for dishes, add
   them, and show the **split bill** (pay for your own, or equal share).
   Also: *"order 10 paneer biryanis"* asks again above ₹2,000, and
   *"something nice"* gets exactly one clarifying question.
6. **MCP live (60s).** In Inspector, connect to `/mcp` with the bearer
   token, list tools, call `get_menu` R001, `add_to_cart` D0001 with
   `extras: ["extra_cheese"]` if suitable, try `place_order` with a
   bogus confirmation (it fails), then `preview_order` → `place_order`
   with the real id (it succeeds). "place_order can never succeed
   without a valid, unexpired, cart-bound confirmation."
7. **Evals + engineering (45s).** Show the README eval table: 40/40
   intents, 0 constraint violations, avg 7.95 tool calls across the full
   conversation, ₹0 cost. Mention 121 pytest tests including
   MCP-over-HTTP with the official client, Docker/Render deployment
   configs, and the honest limitation below.

## Likely questions, with answers

**Why is the agent deterministic instead of an LLM?**
Reproducible evals, zero cost, no API key for reviewers, and safety that
doesn't depend on model behaviour. The planner is behind a small
interface; an LLM planner can replace it for language understanding while
core guardrails and confirmation still enforce safety. That's the right
seam for an LLM.

**How do you stop prompt injection from restaurant data?**
Three layers: descriptions are sanitised before reaching any client; the
agent decides only from structured fields, never description text; and
even a fooled client can't silently add unsafe dishes (it would need an
explicit user-confirmed `confirm_override`) or order without
confirmation, because those checks are in code. Delivery address comes
from the user profile, never restaurant data.

**What if the cart changes after preview?**
The confirmation is bound to a hash of the exact cart — dishes,
quantities and extras. Any change invalidates it; place_order fails and
the client must preview again. Confirmations are also single-use,
user-bound and expire in 10 minutes.

**How do extras and multi-dish carts work?**
Cart lines are keyed by dish + extras, so the same dosa with and without
extra cheese are separate lines with separate totals. Extras have fixed
prices in core (cheese ₹40, paneer ₹60, chicken ₹80, egg ₹30, vegetables
₹25), only suitable main dishes can take them, and diet/allergen rules
apply to the extra itself (warn-and-override, same as dishes). Genie asks
once per main dish and confirms ingredient + amount; it never clears a
cart to add a dish, and dishes from several restaurants sit in one cart,
grouped by restaurant with per-restaurant subtotal, free delivery and ETA.

**How is ETA computed?**
Prep time plus travel: haversine distance from restaurant coordinates to
the user (profile lat/lng or city centre) at 25 km/h + 5 minutes. Search
filters and preview use the same number.

**How does per-user auth work on MCP?**
Each user has an opaque bearer token (stored hashed, with expiry). Every
MCP tool resolves the user from the Authorization header and scopes all
cart/order queries to them. `/api/eval/token` mints a fresh isolated user
for automated tests, per the required contract.

**Why SQLite?**
Zero-setup review and single-instance deployment. Schema is relational
with foreign keys; moving to Postgres for multi-instance production is a
contained change in `app/core.py`, and MCP stateless mode already allows
multiple app instances.

**What are the honest limitations?**
Novel phrasing outside the planner's patterns gets a clarifying question
rather than a guess; the synthetic dataset has mismatched names/menus
and some cities lack whole foods (no biryani dish in Bengaluru), so
Genie labels alternatives honestly instead of pretending; one Hyderabad
eval intent is impossible within budget, so Genie asks to relax it;
saved restaurants are browser-local; voice depends on browser speech
APIs. Next steps: LLM planner behind the same interface, Postgres,
OAuth for MCP, real payments/geocoding.

**Show me a guardrail in code.**
Open `app/core.py`, `_assert_dish_orderable()` and `place_order()`. Point
out they run for REST, Genie and MCP alike because all three call core.

## If something breaks live

- Port busy → restart with `--port 8001`.
- MCP 401 → mint a fresh eval token and re-check the header.
- Slow order status → `ORDER_STEP_SECONDS=5`.
- Voice not working → type instead; it's a browser API limitation.
- Stay calm and narrate: explaining a failure and the fallback is part of
  the walkthrough, not a disaster.
