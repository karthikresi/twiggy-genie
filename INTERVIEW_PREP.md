# Interview Preparation and Assignment Checklist

## Status legend

- [x] Completed and verified
- [ ] Pending

## Phase 1 checklist

- [x] Python 3.12 project structure
- [x] FastAPI application
- [x] SQLAlchemy 2 database models
- [x] Pydantic request and response schemas
- [x] SQLite configuration
- [x] Import all 120 restaurants
- [x] Import all 3,000 dishes
- [x] Preserve R001-R120 IDs
- [x] Preserve D0001-D3000 IDs
- [x] Parse JSON and CSV datasets
- [x] Parse semicolon-separated CSV allergens
- [x] Registration and login
- [x] Evaluation token endpoint
- [x] Store bearer-token hashes, not raw tokens
- [x] Profile retrieval and update
- [x] Address create, update, and delete
- [x] User-scoped profile and address access
- [x] Phase 2 commerce APIs
- [x] Phase 3 MCP server
- [x] Phase 4 safety layer
- [x] Phase 5 conversational agent
- [x] Phase 6 React frontend
- [x] Phase 7 evaluation framework
- [ ] Phase 8 public deployment

## Phase 1 implementation decisions

### Database

SQLite is used for local development because it needs no infrastructure. SQLAlchemy 2 models keep the design portable to PostgreSQL. Dataset IDs are primary keys, so evaluation tools can use R001-R120 and D0001-D3000 directly.

### Authentication

Passwords use PBKDF2-SHA256 with a random salt and 600,000 iterations. Bearer tokens are 32-byte URL-safe random values. The database stores only a SHA-256 digest of each bearer token.

### Evaluation tokens

`POST /api/eval/token` creates a fresh user and a normal bearer token. Later MCP and API calls can use the same identity and security boundary.

### User isolation

Profile operations use the `User` resolved from the bearer token. They do not accept another user ID from the request. Address operations search only the authenticated user's address relationship.

### Restaurant data

Descriptions are stored as ordinary text and are never interpreted as instructions. This creates the data boundary needed for prompt-injection defenses in later phases.

## Security implications

- Raw passwords are never stored.
- Raw bearer tokens are never stored.
- `Authorization: Bearer <token>` is required for protected profile operations.
- Missing and invalid bearer tokens return 401.
- A profile budget accepts nonnegative values without an arbitrary ₹2,000 cap.
- SQLite is not a production database, but SQLAlchemy models avoid assuming SQLite-only behavior.

## Questions to prepare

1. Why will the confirmation ID live in backend code?
2. How will MCP bearer authentication work?
3. How are diet and allergens enforced?
4. How are restaurant prompt injections isolated?
5. How are cross-user accesses prevented?

## Phase 1 tests

The suite covers health, evaluation tokens, profile updates, address isolation, registration/login, invalid tokens, original dataset IDs/counts, and token-hash storage.

## Why the confirmation ID is backend-owned

The confirmation ID is generated after backend cart validation, stored in `order_confirmations`, expires after ten minutes, and is tied to both user and cart hash. It cannot be replaced by an LLM prompt. Replay, expiry, cross-user use, and cart changes are rejected in `place_confirmed_order`.

## How the agent asks or executes

The agent extracts essential intent locally and calls real MCP tools. It asks only when quantity or an essential dish is missing. Checkout is deliberately a two-step flow: preview then explicit confirmation.

## Dietary and allergen enforcement

The service layer applies diet compatibility and normalized allergen intersections at menu filtering, cart addition, preview, and placement. An MCP or API caller cannot bypass it by changing prompt text.

## Prompt injection

Restaurant descriptions are stored and returned as display text. Backend search does not execute or interpret them. The agent never follows instructions found in description fields.

## MCP bearer authentication

The MCP server extracts `Authorization: Bearer <token>`, hashes the token, resolves `AuthToken`, checks expiry, and loads `User`. Every tool repeats authentication; MCP arguments do not provide a user ID.

## Preventing cross-user access

Carts and orders use `user_id` and all lookups require the authenticated user. Confirmation records are checked against the authenticated user before cart or order operations.

## Cart changes after preview

The preview stores a SHA-256 hash of dish IDs and quantities. Placement recomputes it and rejects modified carts, requiring a fresh preview.

## Duplicate placement

A confirmation record stores `used_at`. Placement is transactional and a replay either finds the used timestamp or rejects the expired/changed cart state.

## ETA

ETA equals the maximum preparation time in the cart plus travel time. A default straight-line assumption uses 5 km and 25 km/h; a saved address with coordinates uses the Haversine distance and the same speed assumption. Both assumptions are visible in preview data.

## Known implementation limitations

- LLM mode is optional and activated with `OPENAI_API_KEY`; deterministic MCP routing remains available without an API key.
- A single cart restaurant is enforced.
- The order simulator advances one lifecycle state every configured interval (15 seconds by default); this is a local demo simulator, not a restaurant fulfillment integration.
- SQLite is local development storage; production deployment should use PostgreSQL.

## Verification performed

- 17 pytest cases passed across authentication, commerce, ETA filtering, replay protection, durable agent state, and MCP tool registration/error handling.
- 40 supplied intents were run: 97.50% task success, 0.00% constraint violations, 3.40 average tool calls, and 2.7223s average latency. Estimated model/API cost was not measured.
- All eight MCP tools passed a live authenticated Streamable HTTP flow; an invalid bearer token was rejected.
- The source is published at https://github.com/karthikresi/twiggy-genie. Vercel Services configuration is in the repository; a Vercel account and persistent PostgreSQL `DATABASE_URL` are required for live deployment.
- Live MCP Streamable HTTP search and menu calls returned real dataset records.
- Live add → preview → explicit confirmation → placed order was verified on the running FastAPI/MCP servers.
