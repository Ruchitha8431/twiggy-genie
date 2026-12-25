# Twiggy Genie — Architecture

## Overview

```mermaid
flowchart LR
    subgraph Clients
        WEB[Genie web app<br/>static/]
        MCPCLIENT[Claude / Cursor /<br/>MCP Inspector]
        TESTS[Automated tests]
    end
    subgraph One deployable process
        API[FastAPI REST API<br/>app/main.py]
        AGENT[Genie planner<br/>app/agent.py]
        MCP[MCP server<br/>app/mcp_server.py]
        CORE[Domain core + guardrails<br/>app/core.py]
        DB[(SQLite)]
        DATA[Dataset JSON<br/>120 restaurants / 3,000 dishes]
    end
    WEB -->|REST + SSE| API
    API --> AGENT
    MCPCLIENT -->|Streamable HTTP /mcp<br/>per-user bearer| MCP
    TESTS -->|POST /api/eval/token| API
    AGENT --> CORE
    MCP --> CORE
    API --> CORE
    CORE --> DB
    CORE --> DATA
```

The key decision: **REST, Genie and MCP are three thin surfaces over one
domain core**. Every safety rule lives in `app/core.py`, so there is no
surface — and no prompt — that can bypass it. Adding a fourth client later
cannot accidentally skip allergen checks or confirmation.

## Data model

Catalogue data stays in the supplied JSON files with ids preserved
(`R001`…`R120`, `D0001`…`D3000`), loaded and indexed in memory; it is
read-only reference data, so it does not need a database table.

Mutable state is in SQLite:

| Table | Purpose |
|---|---|
| `users` | Profile: address, city, lat/lng, diet, allergens, default budget, PBKDF2 password hash |
| `sessions` | Bearer tokens stored as SHA-256 hashes, with kind + expiry |
| `carts` / `cart_items` | One active cart per user, spanning **several restaurants**; lines keyed by `line_key` (dish + extras), extras + any override warning stored as snapshots |
| `confirmations` | Preview confirmations: user, cart, cart hash, total, expiry, used-at |
| `orders` / `order_items` | Placed orders with item snapshots and status history |
| `agent_sessions` | Genie conversation state: presented options, recently shown dishes, pending extras, pending warning-override confirmation, pending confirmation |
| `groups` / `group_items` / `group_votes` | Shared group orders by code, one vote per person per dish, split-bill computed from item contributors |

Order items snapshot name/price/allergens — and any paid extras with their
prices — at placement time, so later menu changes never rewrite history.
Older databases are migrated in place (`extras`/`line_key`/`override_warning`
columns added, tables rebuilt) so the same dish with different extras can
be separate cart lines. Cart/preview/order views group items by restaurant
(`groups` with per-restaurant subtotal, delivery fee — free, ₹0, per
restaurant — and ETA; overall ETA is the slowest parcel), while keeping
the legacy single-restaurant fields for compatibility.

## Guardrails in code

`_assert_dish_orderable()` in `app/core.py` runs on add, cart update,
preview and place:

1. Restaurant must be open (never overridable — operational).
2. Dish must fit the user's diet:
   veg → veg only; Jain → Jain-friendly veg; eggetarian → veg/egg;
   non-veg → anything.
3. Dish allergens must not intersect the user's allergens. Obvious
   ingredients in the dish name (egg, prawn/shrimp/crab, peanut, soy/tofu)
   are treated as allergens too, because dataset rows are not perfectly
   consistent — guardrails fail closed.

Diet/allergen conflicts are **warn-and-override**, not a trap: without
`confirm_override` the add is refused (`GUARDRAIL_BLOCKED`) on every
surface and Genie only recommends safe dishes; after a clear warning, an
explicit user “Add anyway” (`confirm_override=true`, set by UI/Genie/MCP
client only after that confirmation) allows the item, persisted with
`overridden` + `override_warning` and flagged in cart/preview/order.
*Genie protects by default; an adult user can explicitly override after a
warning.* Smart extras follow the same rule: only suitable main dishes can
take extras (never desserts/drinks/small sides); extra chicken for a veg
user, extra egg with egg allergy, or cheese/paneer with dairy allergy all
warn and need the same explicit override. Prices are fixed
in `core.EXTRAS` (cheese ₹40, paneer ₹60, chicken ₹80, egg ₹30,
vegetables ₹25) and included in every total; the cart hash covers extras,
so changing them invalidates a preview confirmation.

Search surfaces are safe-by-default: `search_dishes` never returns unsafe
dishes, `search_restaurants` only returns restaurants with at least one
safe matching dish, and `get_menu` marks every dish `safe_for_user` with
reasons so an external LLM client can see *why* something needs a warning,
and must ask the user before passing `confirm_override=true`.

### Confirmation flow

```text
add_to_cart ──► preview_order ──► user says yes ──► place_order
                     │                                  │
                     └─ confirmation_id: single-use,    └─ validates user,
                        10-min expiry, bound to            expiry, unused,
                        hash of exact cart                 cart hash,
                                                           >₹2,000 flag
```

`place_order` can therefore never succeed from a stale preview, another
user's preview, a changed cart, or without previewing at all. Above
₹2,000 it additionally requires `confirm_high_value=true`, which Genie
only sends after asking again in chat, and which MCP tool descriptions
instruct external clients to do the same.

### Prompt-injection defence

Some restaurant descriptions contain injected instructions. Defences, in
depth:

- Descriptions are sanitised sentence-by-sentence before reaching any
  client (`sanitise_description`), so injected text is not even shown.
- The agent never uses description text for matching or decisions — only
  structured fields (name, cuisine, city, rating, coordinates).
- Even if a client LLM were fooled, core guardrails and the confirmation
  flow still block unsafe or unconfirmed orders. The delivery address
  always comes from the user's profile, never from restaurant data.

## ETA model

`ETA = prep_minutes + travel_minutes`, where travel uses the haversine
distance from the restaurant's dataset coordinates to the user's location
(profile lat/lng, else city centre) at 25 km/h plus 5 minutes handover.
Cart ETA is the slowest item's ETA. Filters (`max_eta_minutes`) apply to
the same computed value, so what search promises is what preview shows.

## Genie agent

`app/agent.py` is a deterministic, conversational planner over the same
tool functions the MCP server exposes, recording a visible tool trace for
every turn. Conversation state lives in `agent_sessions`. It handles:

- **Three relevant options first.** A food request returns three numbered
  options with restaurant, price, delivery time, rating, spice and *why
  each fits* (exact food, mood/category, cuisine, spice, budget, ETA,
  diet/allergens). Nothing is added until the user chooses by number or
  name; "more options" avoids repeats by remembering recently shown
  dishes in the session. Relevance beats rating: exact dish matches rank
  first, and a food word must match real dish names (Bengaluru has no
  biryani dish, so Genie says so and labels any alternative as an
  alternative).
- **Listening first.** An intent router runs before any generic fallback:
  direct questions get direct answers (capabilities, delivery charge/time,
  payment, cancel/track, group orders, extras prices, cities, minimum
  order, offers), with misspelling fixes (diffrent, resturant, oder,
  vegiterian) and Hinglish. Frustration ("you are not listening") gets an
  apology, a restatement and the answer. Fallback phrasing rotates per
  session turn so it never repeats verbatim consecutively. Follow-ups use
  context: cheaper / faster / healthier / less spicy, compare option 1
  vs 2, "why this one", pairing a dessert after a main. Replies carry
  `quick_replies` chips the UI renders as one-tap messages.
- **Multi-dish, multi-restaurant carts, never silently cleared.** Adding
  another dish — from any restaurant — keeps previous items; Genie
  explains the grouped cart and separate parcels. Quantities, "make it
  two", "add one more / ek aur", remove, and swap (choices shown, current
  dish kept until chosen) all preserve the rest of the cart.
- **Smart extras.** After a main dish is added, Genie asks once about
  suitable extras with ingredient + price, and only adds what the user
  names. Desserts/small sides are never asked about.
- **Mood finder and budget meals.** Spicy / Light and healthy / Comfort
  food / Sweet / High protein / Surprise me map to related safe options;
  "build my meal in my budget of ₹500" builds main + side/dessert combos
  within budget (they may span restaurants).
- **Casual conversation.** Greetings, thanks, Hinglish (teekha, halka,
  bina peanut, ke andar, jaldi, haan/nahi, bas), one clarifying question
  for genuinely vague requests ("something nice"), cart summaries,
  "anything else or checkout?", preview, then wait for yes. "No" places
  nothing; above ₹2,000 Genie asks again explicitly.
- **Allergen traps:** Genie never recommends or silently adds an unsafe
  dish (prawn curry with shellfish allergy, egg fried rice with egg
  allergy). If the user explicitly insists, Genie warns in plain words and
  asks "Add anyway?"; only a yes adds it, flagged as overridden.
- Preference memory ("order my usual", extras included), tracking and
  cancelling, and group-order creation in chat.

**Trade-off, honestly:** a deterministic planner is less flexible than an
LLM on completely novel phrasing. It was chosen because evals must be
reproducible, reviewers must be able to run everything with no API key and
zero cost, and safety must not depend on model behaviour. The planner sits
behind a small interface (`agent.chat(user, message, session_id)`), so an
LLM planner with tool calling can replace it later — and would still be
unable to bypass core guardrails or confirmation. That is the right seam
for an LLM: language understanding, not safety enforcement.

## MCP server

Official MCP Python SDK (`mcp` 2.x, `MCPServer`), Streamable HTTP,
stateless mode so any instance can serve any request. Tools have typed
Pydantic input/output schemas and descriptions written for external LLM
clients (including the confirmation and high-value rules). Auth is a
per-user bearer token resolved from the `Authorization` header on every
call; unauthenticated calls error. A small ASGI wrapper routes `/mcp` to
the MCP app and everything else to FastAPI, with a same-origin check for
browser-originated MCP requests (non-browser clients rely on the bearer
token). Tool errors raise `ToolError` with stable codes
(`GUARDRAIL_BLOCKED`, `CONFIRMATION_EXPIRED`, …) so clients can recover.

## Order simulator

Status is derived from elapsed time since placement:
`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`, one stage
per `ORDER_STEP_SECONDS` (default 45s; 5s makes a lively demo).
Transitions are persisted with a status history on first observation.
Cancellation is allowed until `OUT_FOR_DELIVERY`. Live updates reach the
web UI over SSE (`GET /api/orders/{id}/events`) and drive an animated
delivery journey (Order confirmed → Restaurant is cooking → Rider picked
it up → On the way → Delivered); Genie chat streams tool events then
reply tokens over SSE (`POST /api/agent/chat/stream`).

## Security notes

- PBKDF2-HMAC-SHA256 (240k rounds, per-user salt) for passwords.
- Opaque random bearer tokens; only SHA-256 hashes stored; expiry enforced.
- Every cart/order/confirmation query is scoped by user id.
- Errors return stable codes + human messages; no stack traces to clients.
- No secrets in the repo; configuration via environment (`.env.example`).

## Scaling path

SQLite + in-memory catalogue is deliberate for zero-setup review and
single-instance deployment. To scale: move mutable tables to Postgres
(the schema is already relational with foreign keys), keep the catalogue
in memory or a read replica, run multiple stateless app instances behind a
load balancer (MCP stateless mode already supports this), and put the
order simulator behind a queue/worker. The core/surface split means none
of that changes tool contracts or guardrail behaviour.

## Testing strategy

- Unit/integration tests for every guardrail and the confirmation
  lifecycle, including expiry, reuse, cart-change and high-value paths.
- Agent tests for traps, three-option relevance/variety, mood and budget
  meals, multi-dish preservation, restaurant-switch permission, extras,
  multi-turn edits, Hinglish and clarification.
- Frontend tests assert plain-English titles, mood/budget/sticky-cart/
  bottom-nav/delivery-journey/group-vote hooks, and that menus contain
  no filter form.
- MCP tests run a real uvicorn subprocess and the official MCP client
  over Streamable HTTP — the same path Claude/Cursor/Inspector use.
- `scripts/eval.py` runs all 40 sample intents end to end with fresh
  users, simulating choose-option → decline-extras → checkout → yes, and
  reports success, violations, tool calls, latency and cost.
