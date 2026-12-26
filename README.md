# Twiggy Genie

Twiggy Genie is a food-ordering backend, remote MCP server, and React chat app using the supplied restaurant, dish, and intent datasets.

## Run locally (Windows PowerShell)

Install backend dependencies once:

```powershell
Set-Location "D:\twiggy_genie_v1"
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env -ErrorAction SilentlyContinue
```

Run each service in its own terminal, all from the project directory:

**Terminal 1 — Commerce API**

```powershell
Set-Location "D:\twiggy_genie_v1"
.\.venv\Scripts\Activate.ps1
python -m uvicorn app.main:app --reload --port 8000
```

**Terminal 2 — MCP server**

```powershell
Set-Location "D:\twiggy_genie_v1"
.\.venv\Scripts\Activate.ps1
python -m app.mcp.server
```

**Terminal 3 — Web app**

```powershell
Set-Location "D:\twiggy_genie_v1\frontend"
npm install
npm run dev
```

Preview the application at **http://127.0.0.1:5173**. The first screen lets you choose city, diet, allergens, and a default budget (₹500 initially); select **Start ordering** to create a fresh evaluation user and open chat. Search results display structured dish and restaurant details. Checkout shows an itemized order preview and waits for explicit confirmation. The supplied dataset does not include dish photos. Try:

1. `Find spicy vegetarian food under ₹300`
2. `Add two dosas`
3. `Make it three`
4. `Checkout`
5. Reply `Yes, place the order`

The chat shows MCP tool calls and the cart panel updates after each turn. The order is not placed until the last explicit confirmation.

Other useful URLs:

- API docs: http://127.0.0.1:8000/docs
- API health: http://127.0.0.1:8000/health
- MCP Streamable HTTP endpoint: http://127.0.0.1:8001/mcp

## Test bearer token

The automated evaluation contract returns both `token` (required contract field) and `access_token` (OAuth-style compatibility field). The same token authenticates Commerce API and MCP requests.

```powershell
$body = @{
  diet = "veg"
  allergens = @("peanut")
  city = "Bengaluru"
  budget = 500
} | ConvertTo-Json

$result = Invoke-RestMethod -Method Post `
  -Uri "http://127.0.0.1:8000/api/eval/token" `
  -ContentType "application/json" -Body $body
$token = $result.token
$token
```

MCP Inspector configuration:

```json
{
  "type": "streamable-http",
  "url": "http://127.0.0.1:8001/mcp",
  "headers": {
    "Authorization": "Bearer <token>"
  }
}
```

## Dataset and implementation

Seed data is in [`twiggy_genie_v1/`](./twiggy_genie_v1): 120 restaurants, 3,000 dishes, and 40 intents. The importer preserves IDs and reads JSON preferentially, falling back to CSV (including semicolon-separated allergens).

Architecture and tradeoffs: [`ARCHITECTURE.md`](./ARCHITECTURE.md) and [`INTERVIEW_PREP.md`](./INTERVIEW_PREP.md).

## Evaluation and tests

Run backend tests:

```powershell
Set-Location "D:\twiggy_genie_v1"
.\.venv\Scripts\Activate.ps1
python -m pytest -q
```

Run all supplied intents through the actual chat API and MCP tools (the evaluator starts a local MCP server if one is not already listening):

```powershell
python evaluation\run_evaluation.py
```

The evaluation runner disables the optional LLM classifier to keep runs deterministic and report model API cost as **$0.0000 USD**; database and hosting costs are excluded. The generated per-intent results are in [`reports/evaluation.md`](./reports/evaluation.md) and [`reports/evaluation.json`]. Review failures as well as successes.

## Deploy on Vercel

The root [`vercel.json`](./vercel.json) defines a Vercel Services deployment with a Vite frontend and a FastAPI backend. The backend serves the authenticated MCP endpoint at `/mcp`; the frontend and API share one deployment origin.

1. Import [the public GitHub repository](https://github.com/karthikresi/twiggy-genie) into Vercel with Services enabled.
2. Provision a persistent PostgreSQL database (Neon is suitable) and set `DATABASE_URL` in the Vercel project environment variables. Use a PostgreSQL connection URL; never commit it or paste it into chat.
3. Leave `MCP_SERVER_URL` unset in Vercel: the agent uses `VERCEL_PROJECT_PRODUCTION_URL` so its internal MCP calls avoid protected per-deployment URLs. The server allows that exact production host while keeping DNS-rebinding protection enabled. The existing local `.env.example` value is only for local MCP development.
4. Optionally set `OPENAI_API_KEY` and `OPENAI_MODEL` to enable LLM intent classification. Without them, deterministic routing is used.
5. Deploy and verify `/health`, `/api/eval/token`, and `/mcp` on the deployment domain.

Vercel's filesystem is not persistent, so the app intentionally rejects SQLite when `VERCEL` is set. Order progression is advanced during order tracking requests rather than relying on a background worker that serverless functions cannot keep alive.
The dataset is seeded with batched inserts on the first database-backed request, rather than delaying every serverless cold start with a full import.

## Current verification

- Backend test suite: **23 passed** (`python -m pytest -q`).
- Frontend production build: passed (`Set-Location frontend; npm run build`).
- End-to-end evaluation: **40 intents**, **97.50% task success**, **0.00% constraint violations**, **3.40 average tool calls**, **2.6286s average latency**, and **$0.0000 USD model API cost** (deterministic run; hosting/database costs excluded). Intent 34 is unfulfillable with the supplied catalog: Hyderabad has no vegetarian item at or below ₹150; Genie states the constraint and offers to raise the budget or search nearby.
- Live MCP Streamable HTTP flow passed for all eight tools, including preview → confirmed placement → track → cancel; an invalid bearer token was rejected.
- MCP tools: `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`.
- Order placement requires a user-owned, expiring preview confirmation ID; the server rejects replay and cart changes.
- Order simulator advances `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`; default step interval is 15 seconds and configurable with `ORDER_STATUS_INTERVAL_SECONDS`.

The optional LLM intent classifier is configured with `OPENAI_API_KEY` and `OPENAI_MODEL`. Without a key, deterministic routing is used. No API key is required to run the local demo.

Source code is published at [github.com/karthikresi/twiggy-genie](https://github.com/karthikresi/twiggy-genie). The live Vercel deployment is [twiggy-genie-red-eight.vercel.app](https://twiggy-genie-red-eight.vercel.app); `/health`, authenticated API requests, and an end-to-end chat search have been verified.
