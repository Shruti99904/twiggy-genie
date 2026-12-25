# Twiggy Genie

Food ordering through an MCP server and a web agent that uses the same tools. One Python service holds the commerce API, the MCP endpoint (`/mcp`) and the chat UI.

**Live:** _add your URL here_

## Run it

Python 3.12 or newer.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env        # add your model key
set -a; source .env; set +a
uvicorn app.main:create_app --factory --port 8000
pytest -q
```

If you change `PORT`, pass the same value to `--port`: Genie calls its own `/mcp` on that port.

Without `LLM_API_KEY`, Genie runs a keyword fallback. It handles simple requests only and says so in the UI.

## Test logins

| Email | Password | Profile |
|---|---|---|
| veg@demo.twiggy | demo-pass-123 | Bengaluru, veg, peanut allergy, ₹500 |
| nonveg@demo.twiggy | demo-pass-123 | Bengaluru, non-veg, ₹800 |

## Get an MCP token

```bash
curl -X POST $URL/api/eval/token -H 'Content-Type: application/json' \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

Connect with MCP Inspector (`npx @modelcontextprotocol/inspector`): transport **Streamable HTTP**, URL `$URL/mcp`, header `Authorization: Bearer <token>`.

Cursor (`mcp.json`):

```json
{"mcpServers":{"twiggy":{"url":"https://YOUR-HOST/mcp","headers":{"Authorization":"Bearer TOKEN"}}}}
```

## Tools

`search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`, plus `order_history`. All have typed input and output schemas.

`add_to_cart` sets the quantity (0 removes the dish). `place_order` takes a `confirmation_id` that expires in 5 minutes, works once, and is void if the cart changes. Above ₹2,000 it also needs `confirm_high_value: true`.

## Deploy (Render)

1. Push this repo to GitHub.
2. In Render: **New > Blueprint**, pick the repo. `render.yaml` does the rest.
3. Set `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL`.

The free plan sleeps when idle, so the first request can take about a minute. Its disk is temporary: after a restart, new accounts, orders and tokens are gone. Demo logins are re-created.

## Feature status

| Item | Status |
|---|---|
| M1 auth and profile | Done |
| M2 commerce API and simulator | Done (see opening hours below) |
| M3 MCP server | Done. Tested with the official Python SDK client; not yet with Inspector, Cursor or Claude Desktop |
| M4 agent | Done. The model path is tested with a scripted model only, until a real key is run |
| M5 guardrails in code | Done |
| M6 evals | Script done; results below are from the keyword fallback |
| G1 streaming | Tool trace streams step by step; reply text arrives whole |
| G2 past orders | `order_history` tool and "my usual" |
| G3 live tracking | Done (SSE) |
| Voice | Browser speech APIs; needs checking in your browser |
| Hinglish | Depends on the model; the fallback knows a few words |
| Group orders, weather suggestions | Not built |

## Choices to know about

- **Opening hours** are not enforced by default; `is_open: false` is, as the dataset notes require. Set `ENFORCE_OPEN_HOURS=true` to also apply `open_hours` (IST).
- **ETA** is `prep_minutes` plus straight-line distance at 20 km/h. A user's location defaults to the centre of the city's restaurants.
- **No delivery fee or tax**: the dataset has none.

## Evals

```bash
python evals/run.py --base http://127.0.0.1:8000
```

It runs all 40 organiser intents and writes [evals/RESULTS.md](evals/RESULTS.md). Latest run: **keyword fallback, not an LLM**: 38/40, 0 constraint violations, 4.5 tool calls per task.

The two failures (#20 and #34, "a dessert under 150" with a tree-nut allergy): Genie found nothing safe and asked whether to relax a limit. For Mumbai we checked the data and no such dessert exists, so asking is right, but the script counts it as a fail because nothing was ordered.

Limits of the script: for "refuse or offer an alternative" and injection intents it only checks that there was an answer and no safety violation, not the wording. The keyword fallback was tuned while looking at these intents, so the score does not predict unseen requests.

## AI usage log

| When | Tool | What for |
|---|---|---|
| 25 Dec | Claude | Generated the first version of the code, tests, eval script and docs from the brief and dataset |

_Add your own entries for what you review, change and debug._
