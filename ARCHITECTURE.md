# Twiggy Genie Architecture

```text
React/Vite frontend
  |
  v
FastAPI Commerce API / Agent API
  |                         |
  |                         v
  |                   MCP Streamable HTTP client
  |                         |
  v                         v
SQLAlchemy business models  MCP server
  |
  v
SQLite development / PostgreSQL production
```

The bearer token is opaque: the raw token is returned once and its SHA-256 hash is stored. FastAPI and MCP resolve the same user identity. Safety rules are implemented in backend service code, not only in prompts. Restaurant descriptions are untrusted text and are never parsed as instructions.
