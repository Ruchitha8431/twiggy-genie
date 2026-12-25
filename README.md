# Twiggy Genie

Order food from any AI assistant, over MCP — safely.

Twiggy Genie is a complete food-ordering system with three pieces that share
one guarded core:

1. **Commerce backend** — auth, profiles, restaurant/dish search with
   filters and distance-based ETA, carts, orders and an order-status
   simulator, seeded from the supplied dataset (120 restaurants, 3,000
   dishes, ids preserved).
2. **MCP server** — remote Streamable HTTP at `/mcp`, per-user bearer auth,
   typed tool schemas, and a confirmation flow that makes it impossible to
   place an order without a valid, unexpired `confirmation_id` from
   `preview_order`.
3. **Genie web agent** — a realistic, plain-English food-delivery web app:
   location header, “What are you in the mood for?” (Spicy, Light and
   healthy, Comfort food, Sweet, High protein, Surprise me), “Build my
   meal in my budget”, food category tiles, restaurant cards with visual
   food panels, ratings, delivery time, starting price and popular
   dishes, veg/egg/non-veg marks, saved restaurants, a sticky cart bar
   and mobile bottom navigation. Genie converses like a person: it
   shows **three related, safe options** (restaurant, price, delivery
   time, rating and why each fits), lets you choose by number or name,
   ask for more options, add several dishes and quantities, asks about
   **smart extras** on main dishes, summarises the cart, asks if you
   want anything else, previews the order and only places it after you
   say yes. It **never removes food from your cart without your
   permission**, and you can **order from different restaurants in one
   cart**: the cart, preview and order are grouped by restaurant (each
   with its own subtotal, free delivery and delivery time; grand total
   and overall time on top), and each restaurant sends its own parcel.
   Genie also **listens**: ask it a direct question — even with spelling
   mistakes, e.g. “im asking can i order from diffrent restaurants” —
   and it answers that question first instead of repeating a generic
   prompt; it handles capability questions, Hinglish, follow-ups like
   “cheaper” / “faster” / “compare 1 and 2”, and quick-reply chips.
   Every restaurant card has an **arrow that opens its menu right there
   under the card** (tap again to close; no scrolling to the bottom).
   Menus have no filters: opening a
   restaurant always shows all of its dishes, popular dishes first,
   with quantity controls and extras choices; food search happens in
   the browse search or by asking Genie. Also included: streaming chat
   with a visible “What Genie checked for you” trace, an animated live
   delivery journey (Order confirmed → Restaurant is cooking → Rider
   picked it up → On the way → Delivered) over SSE, voice in/out,
   Hinglish, preference memory, group orders with **voting and split
   bill**, and time-of-day suggestions. Search is food-first: typing a
   dish (dosa, paneer) only returns restaurants that serve it — never a
   place that merely has the word in its synthetic name.

Guardrails are enforced **in code** (`app/core.py`), not in a prompt.
By default a dish containing a user's allergen or breaking their diet is
refused on every surface (web UI, REST, Genie, MCP), and Genie only ever
recommends safe dishes. But the user is not trapped: after a clear
plain-English warning they can explicitly choose **“Add anyway”**
(`confirm_override=true` in REST/MCP, only ever set after that explicit
confirmation); the item stays flagged with its warning in cart, preview
and order. A closed restaurant still cannot take orders at all. Restaurant descriptions are
treated as untrusted data and sanitised, so injected instructions in menu
text cannot steer ordering.

## Quick start

You need Python 3.11+ (3.12 recommended). No API keys are required.

### macOS / Linux

```bash
cd twiggy-genie
./run.sh
```

Or manually:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

### Windows (PowerShell or Command Prompt)

```bat
cd twiggy-genie
run.bat
```

Or manually:

```bat
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Then open <http://127.0.0.1:8000>, create an account, set your city, what
food you eat, ingredients you must avoid and your usual budget, and try
“Ask Genie to order for you”:

> order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian

Genie shows what it checked, lets you review the exact cart and total,
and waits for your "yes" before ordering. Try also: `make it two`, `swap it for something less
spicy`, `mujhe teekha veg khana chahiye, bina peanut, 300 ke andar`,
`track my order`, `order my usual`.

Useful URLs once running:

| URL | What |
|---|---|
| `/` | Plain-English Genie web app |
| `/health` | Health + dataset counts |
| `/docs` | Interactive REST API docs (FastAPI) |
| `/mcp` | MCP Streamable HTTP endpoint (bearer token required) |

## Test token (required contract)

Automated tests and MCP clients get a fresh user like this:

```bash
curl -X POST http://127.0.0.1:8000/api/eval/token \
  -H 'Content-Type: application/json' \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

Response: `{"token": "twg_...", "user": {...}, "mcp_endpoint": "/mcp"}`.
Use the token as `Authorization: Bearer <token>` for both the REST API and
the MCP endpoint. Every call creates a brand-new isolated user.

## MCP server

Endpoint: `POST /mcp` (Streamable HTTP, stateless, per-user bearer auth).

Required tools, plus helpful extras:

| Tool | Purpose |
|---|---|
| `search_restaurants` | Filters: query, city, cuisine, veg, price, rating, ETA |
| `search_dishes` | Safe-only dish search with price/ETA/spice filters |
| `get_menu` | Menu by restaurant id (e.g. `R001`); dishes marked safe/unsafe |
| `add_to_cart` | Add a dish (e.g. `D0001`), optionally with `extras` (see below); guardrail-blocked if unsafe/closed; never clears an existing cart |
| `view_cart` | Current cart, total, ETA, warnings |
| `remove_from_cart` / `update_cart_item` / `clear_cart` | Cart edits |
| `preview_order` | Exact preview + single-use, expiring `confirmation_id` |
| `place_order` | Requires that `confirmation_id`; above ₹2,000 also requires `confirm_high_value=true` after asking again |
| `track_order` / `cancel_order` | Order lifecycle |
| `get_profile` | The authenticated user's diet/allergens/city/budget |

### MCP Inspector

```bash
npx @modelcontextprotocol/inspector
```

Choose transport **Streamable HTTP**, URL `http://127.0.0.1:8000/mcp`, and
add header `Authorization: Bearer <token from /api/eval/token>`.

### Claude Desktop / Cursor

Add a remote MCP server pointing at your deployed URL with the bearer
header. Example shape (adjust to your client's config format):

```json
{
  "mcpServers": {
    "twiggy-genie": {
      "url": "https://YOUR-DEPLOYED-HOST/mcp",
      "headers": { "Authorization": "Bearer twg_YOUR_TOKEN" }
    }
  }
}
```

For a purely local client that only supports stdio servers, run the app and
use a Streamable-HTTP-capable client (Inspector, Cursor, Claude Code:
`claude mcp add --transport http twiggy-genie http://127.0.0.1:8000/mcp --header "Authorization: Bearer twg_YOUR_TOKEN"`).

## Smart extras

Main dishes (dosa, biryani, paneer, noodles, thali…) can take paid
extras. Genie asks once per main dish and confirms the ingredient and
amount before adding; the menu shows the same choices as tick-boxes.
Desserts, drinks and small sides are never offered extras.

| Extra | Price | Guardrail |
|---|---|---|
| Extra cheese | +₹40 | Warns for dairy allergy; needs explicit override |
| Extra paneer | +₹60 | Warns for dairy allergy; needs explicit override |
| Extra chicken | +₹80 | Warns unless non-vegetarian; needs explicit override |
| Extra egg | +₹30 | Warns unless eggetarian/non-veg or egg allergy; needs explicit override |
| Extra vegetables | +₹25 | Safe for every diet |

Extras are stored on cart and order lines, included in totals and the
preview, and changing them invalidates a preview confirmation. The same
dish with different extras is a separate cart line. REST
(`POST /api/cart/items` with `"extras": ["extra_cheese"]`,
`POST /api/cart/items/{dish_id}/extras`) and MCP `add_to_cart` /
`update_cart_item` accept the same optional field.

## How ordering safety works

- **Allergens & diet — warn, don't trap:** checked in `app/core.py` on
  every `add_to_cart`, cart update, preview and place — for every surface.
  Without `confirm_override` a conflicting dish/extra is refused
  (`GUARDRAIL_BLOCKED`) and Genie never recommends or silently adds one.
  After a clear warning, an explicit user “Add anyway”
  (`confirm_override=true`) allows it, flagged with `overridden` +
  `override_warning` through cart, preview and order. Obvious ingredients
  in dish names (egg, prawn, peanut…) count as allergens too, so dataset
  inconsistencies fail closed. In short: *Genie protects by default; an
  adult user can explicitly override after a warning.*
- **Multi-restaurant carts:** one cart/order can span several restaurants.
  `view_cart`/`preview_order`/`track_order` return `groups` (per-restaurant
  items, subtotal, delivery fee — currently free, ₹0, from each restaurant —
  and ETA), `restaurants` and `restaurant_count`, alongside the legacy
  single-restaurant fields. Overall ETA is the slowest parcel.
- **Confirmation:** `preview_order` returns a `confirmation_id` bound to
  the user and a hash of the exact cart, expiring in 10 minutes, single-use.
  Changing the cart invalidates it. `place_order` without a valid id fails.
- **High value:** totals above ₹2,000 need an explicit second confirmation
  (`confirm_high_value=true`); Genie asks again in chat before passing it.
- **Injection defence:** restaurant descriptions are sanitised before they
  reach any client, and the agent never uses description text for decisions.
- **Closed restaurants** cannot take orders; search excludes them by default.
- **Per-user isolation:** every cart/order query is scoped to the token's user.
- **Auth:** PBKDF2-HMAC-SHA256 password hashing; opaque bearer tokens stored
  only as SHA-256 hashes with expiry.

## Evals

```bash
python scripts/eval.py            # all 40 intents, in-process, isolated DB
python scripts/eval.py --base-url http://127.0.0.1:8000
```

Each intent gets a fresh eval user. The harness simulates the real
conversation: Genie presents three options, the simulated user chooses
option 1, declines extras, says checkout, every expectation is checked
against the preview cart, then the user says yes and the placed order
is verified. Ambiguous/impossible requests must end in a clarifying
question instead of a guess.
Full per-intent results are in `eval_results.json`.

Latest run (this repo, in-process):

| Metric | Result |
|---|---|
| Tasks | 40 |
| Task success | **40 / 40 (100%)** |
| Constraint violations | **0** |
| Average tool calls | 7.95 |
| Average latency | 30.7 ms |
| p95 latency | 75.8 ms |
| Total cost | ₹0 (deterministic planner, no external LLM calls) |

Honest note: one intent ("a dessert under 150" in Hyderabad) has no dish
in that city under ₹150 in the dataset (minimum price there is ₹184), so
Genie correctly asks to relax the budget instead of violating it; the eval
counts that safe clarification as success, with zero violations. Latency is
machine-dependent; re-run the script for your numbers.

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest tests -q
```

121 tests cover auth/isolation, the eval-token contract, filters/delivery
time, plain-English frontend titles, city-specific food types, automatic
filter updates, saved restaurants, food-first discovery, menus without
filters, three relevant varied options, mood finder, budget meals,
multi-dish and multi-restaurant carts (core/REST/MCP/Genie/group), warn-and-override guardrails, expandable in-place menus, Genie listening (direct questions, misspellings, frustration, cheaper/faster follow-ups, pairing), smart
extras pricing/guardrails/persistence, group voting and split bill,
closed restaurants, allergen/diet default refusal + explicit override, the full confirmation lifecycle
(bogus/expired/reused/cart-changed/high-value), order lifecycle/cancel,
injection sanitising, group orders, agent multi-turn/Hinglish/traps, and
MCP protocol integration over real HTTP using the official MCP client.

## Deployment

One process serves the UI, API and MCP endpoint, so any Python host works.

**Render:** push to GitHub, create a Web Service from the repo — `render.yaml`
is included (build: `pip install -r requirements.txt`, start:
`uvicorn app.main:app --host 0.0.0.0 --port $PORT`, health check `/health`).

**Docker:**

```bash
docker compose up --build
# or: docker build -t twiggy-genie . && docker run -p 8000:8000 twiggy-genie
```

**Any PaaS** (Railway/Fly/Heroku-style): `Procfile` is included. Set
`PORT` if your host requires it. Optional env vars are documented in
`.env.example` (`ORDER_STEP_SECONDS` controls simulator speed; use `5` for
a lively demo, `45` default).

After deploying, verify: `GET https://YOUR-HOST/health`, open the UI, get a
test token, and connect MCP Inspector to `https://YOUR-HOST/mcp`.

Note: SQLite is used for zero-setup local runs and single-instance deploys.
For multi-instance production, move to Postgres (see `ARCHITECTURE.md`);
the domain logic is isolated in `app/core.py` to make that swap contained.

## GitHub (public repo)

The brief requires a public repo created after the brief unlocked:

```bash
cd twiggy-genie
git init
git add .
git commit -m "Twiggy Genie: commerce backend, MCP server and Genie agent"
git branch -M main
git remote add origin https://github.com/YOUR-USERNAME/twiggy-genie.git
git push -u origin main
```

Create the empty public repository on GitHub first (no README/.gitignore
initialisation, to avoid merge conflicts), then run the commands above.
`.gitignore` already excludes `.venv`, databases and caches.

## REST API summary

Auth: `POST /api/auth/signup|login|logout`, `GET|PATCH /api/profile`,
`POST /api/eval/token`.
Commerce: `GET /api/restaurants`, `GET /api/restaurants/{id}/menu`,
`GET /api/dishes/search`, cart CRUD under `/api/cart`,
`POST /api/cart/preview|place`, `GET /api/orders`, `GET /api/orders/{id}`,
`POST /api/orders/{id}/cancel`, `GET /api/orders/{id}/events` (SSE).
Agent: `POST /api/agent/chat`, `POST /api/agent/chat/stream` (SSE with
tool/token/cart/order/done events). Extras: `GET /api/suggestions`,
cart extras under `/api/cart/items/{dish_id}/extras`, group orders with
voting under `/api/groups` (`POST|DELETE /api/groups/{code}/votes`,
split bill in the group response). Full schemas at `/docs`.

## Project layout

```text
app/core.py        Domain logic + guardrails + SQLite (single source of truth)
app/agent.py       Genie deterministic planner over the same tool functions
app/mcp_server.py  MCP tools (typed schemas, per-user auth)
app/main.py        FastAPI REST API + static UI + /mcp delegation
static/            Genie web app (no build step, no CDN)
data/              Supplied dataset: restaurants, dishes, intents
scripts/eval.py    40-intent eval runner
tests/             pytest suite incl. MCP-over-HTTP integration
```

See `ARCHITECTURE.md` for design decisions and `WALKTHROUGH.md` for a
demo script.

## Troubleshooting

- **Port already in use:** run with `--port 8001` and open that port.
- **`python` not found on Windows:** install Python from python.org and tick
  "Add Python to PATH", then re-run `run.bat`.
- **MCP client gets 401:** the bearer token is missing/expired — mint a new
  one from `/api/eval/token` and check the `Authorization` header.
- **Order status moves slowly:** that is the simulator; set
  `ORDER_STEP_SECONDS=5` for demos.
- **Voice buttons:** speech recognition needs a Chromium-based browser and
  microphone permission; typing always works.
## Test logins

No shared password is needed. Create a fresh test account from the
sign-up page, for example city Bengaluru, diet Veg, allergen Peanut,
budget 500. For automated tests and MCP clients, use
POST /api/eval/token as described above; every call creates a fresh
isolated user and returns a bearer token for /mcp.

## Feature status

Done: auth and profiles, restaurant and dish search, menus,
multi-restaurant carts, preview and confirmation, order tracking and
cancellation, authenticated Streamable HTTP MCP server, Genie web
agent with streaming replies and visible tool trace, guardrails in
code, smart extras, mood finder, budget meal builder, group orders
with voting and split bill, voice input/output where the browser
supports it, Hinglish prompts, preference memory, evals and tests.

Known limits: Genie uses a deterministic planner instead of an
external LLM, so very new phrasing may get one clarifying question.
Saved restaurants are browser-local. The free deployment may sleep
after inactivity, so the first request can be slow. SQLite is used
for single-instance deployment; Postgres is the production scale-up
path described in ARCHITECTURE.md.

## AI usage log

I used an AI assistant during development for brainstorming,
implementation help, debugging, test writing and documentation
drafting. I reviewed the product behaviour myself, tested the website
flows, reported mistakes from real use, and asked for fixes until the
flows worked. The final design choices, guardrail behaviour and
submission checks were reviewed by me. No secrets or personal data
are included in this repository.
