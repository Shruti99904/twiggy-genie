# Architecture

```mermaid
flowchart LR
  Browser -->|REST + SSE| Web[Web routes]
  Web --> Genie[Genie agent]
  Genie -->|chat completions| LLM
  Genie -->|MCP over HTTP, user token| MCP[MCP server /mcp]
  External[Claude, Cursor, Inspector] -->|MCP, user token| MCP
  Web --> Service[Commerce service]
  MCP --> Service
  Service --> Guard[Guardrails]
  Service --> DB[(SQLite)]
```

## Data model

```mermaid
erDiagram
  users ||--o{ tokens : has
  users ||--o{ cart_items : has
  users ||--o{ confirmations : has
  users ||--o{ orders : places
  restaurants ||--o{ dishes : serves
  dishes ||--o{ cart_items : in
  restaurants ||--o{ orders : receives
```

## Safety

- **Diet and allergens** are checked in the service at add, preview and placement. A request can make the diet stricter or add allergens, never relax the profile.
- **Stated limits** ("no peanuts", "under ₹300") are read from the user's words and written over the model's tool arguments.
- **Ordering**: the model is not given `place_order`. Code calls it only when the user's message is a yes to a pending preview.
- **Why the confirmation id is in code**: a prompt is a request that a model can ignore or be talked out of. The id is a database row bound to the user and a hash of the cart, with an expiry and single use, so no wording can bypass it.
- **Injection**: restaurant descriptions never leave the server. Names are length-limited and filtered. Even if a model were fooled, the checks above still apply.
- **Limit of the design**: an external MCP client could call `preview_order` then `place_order` without asking its user. The server can require the id but cannot prove a human said yes.

## Ask or act

The model is told to ask one question only when there is no dish, cuisine, meal or taste to search for; otherwise it acts and shows a preview, which is cheap to reject. The keyword fallback follows the same rule in code.

## Auth

Passwords use scrypt with a per-user salt. Tokens are random, stored as SHA-256 hashes, and expire. No tool accepts a user id. Login and signup are rate limited per address, chat per user. `/api/eval/token` is open because the contract requires it.

## Trade-offs

| Choice | Gain | Cost |
|---|---|---|
| One service | One deploy, one set of rules | Cannot scale parts separately |
| SQLite | No setup | Single instance, lost on free-tier restart |
| Order status derived from elapsed time | No worker, survives restarts | Fixed pace, no real events |
| Chat history in memory | Simple | Lost on restart |
| Order summary written by code | Shown numbers match charged numbers | Stiffer wording |
