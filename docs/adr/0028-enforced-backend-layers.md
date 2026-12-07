---
status: superseded by [ADR-0029](0029-backend-layer-folders.md)
date: 2026-12-07
deciders: Sebastian Eibl
scope: backend
---

# Enforced import layers in the backend

## Context and Problem Statement

The backend package is flat: server modules (`main`, `api/`, `mcp_server/`, `security`),
storage, search and the domain models sit side by side in `sim_atlas/`. In practice the
imports already point one way. Only the server modules use FastAPI, FastMCP, PyJWT and
pydantic-settings; storage and search need only pydantic and numpy. Nothing enforced this,
and it had already slipped once: `get_storage_backend()` in `storage/` read the settings
itself, and importing `sim_atlas.settings` wrote a config file.

How do we keep the dependency direction from eroding, and keep storage and search usable
without the server stack?

## Considered Options

* Convention only, documented in `backend/CLAUDE.md`
* Enforce the layers with `import-linter` contracts in CI
* Split storage and search into a separate distribution

## Decision Outcome

Chosen option: **enforce the layers with `import-linter`**. Conventions erode without a
check, and a separate distribution adds a lockstep release with no consumer outside the
backend today.

Layers, top to bottom; each may import only the layers below it:

| Layer | Modules |
|---|---|
| CLI | `cli` |
| App | `main` |
| Surfaces | `api`, `mcp_server` (must not import each other) |
| Server support | `security`, `dependencies`, `static_files`, `settings` |
| Storage | `storage` |
| Search | `search`, `embedding` |
| Domain | `models`, `type_utils`, `node_text`, `exceptions` |

A second contract forbids storage, search and the domain modules from importing `fastapi`,
`starlette`, `fastmcp`, `uvicorn`, `jwt` and `pydantic_settings`, directly or through
another module.

Settings are read only above the storage layer, never at import time. The storage factory is
`create_storage(path, embedding_config)` in `storage/storage_interface.py`; it replaces the
`get_storage_backend()` named in [ADR-0023](0023-embedding-providers-as-extras.md), which read
the settings itself. `Settings.embedding_config()` maps the settings to the `EmbeddingConfig`,
and the app's lifespan in `main.py` passes it to `create_storage()`.

The contracts live in `backend/pyproject.toml` (`[tool.importlinter]`); CI runs
`uv run lint-imports` in the backend job.

### Consequences

* Good: a wrong-way import fails CI with the import chain that causes it.
* Good: storage and search stay importable as a library, without the server stack or a
  config file.
* Good: a later split into folders per layer, or into a separate distribution, is checked by
  the same contracts instead of by review.
* Bad: moving or adding a top-level module means updating the contracts.
