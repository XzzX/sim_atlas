---
status: accepted
date: 2026-12-07
deciders: Sebastian Eibl
scope: backend
---

# One folder per backend layer, with `sim_atlas.server:app` as the app's import path

## Context and Problem Statement

[ADR-0028](0028-enforced-backend-layers.md) enforces the backend's import layers with
`import-linter`, but over a flat package: each layer was a list of top-level modules in the
contract, and a reader could not see the layers in the file tree. `models.py` mixed the stored
records with the search request and response models, and its name was easy to confuse with the
shared `sim_atlas_models` package.

## Considered Options

* Keep the flat layout; the contracts already enforce the layers
* One folder per layer

## Decision Outcome

Chosen option: **one folder per layer**. The enforcement from ADR-0028 is unchanged; the
contracts now name folders instead of modules.

| Layer | Folder | Contents |
|---|---|---|
| CLI | `cli/` | `sim-atlas`, `sim-atlas-access-token` |
| Server | `server/` | `main.py` (app, lifespan), `api/`, `mcp/`, `security`, `dependencies`, `static_files`, `settings` |
| Storage | `storage/` | `StorageInterface`, `FileSystemStorage`, workflow graph |
| Search | `search/` | keyword, substring, semantic, fusion, `embedding`, `queries` |
| Domain | `domain/` | `records`, `type_utils`, `node_text`, `exceptions` |

* Each layer may import only the folders below it. Inside `server/`, `main` sits above
  `api | mcp` (which must not import each other), which sit above `security`, `dependencies`,
  `static_files` and `settings`.
* Storage, search and domain must not import the server stack (`fastapi`, `starlette`,
  `fastmcp`, `uvicorn`, `jwt`, `pydantic_settings`).
* `models.py` is split: `domain/records.py` holds the stored records (`NdArray`,
  `NodeMetadata`, `ExecutionResultMetadata`), `search/queries.py` the search, filter and
  suggest models.
* The app's public import path is `sim_atlas.server:app`; `server/__init__.py` exports only
  `app`. The module that builds it is `server/main.py`, not `server/app.py`: a module named
  `app` would be shadowed by the exported `app` object, so `sim_atlas.server.app` would no
  longer name the module.
* The built web apps stay in `sim_atlas/static/`, where `scripts/build` puts them.

### Consequences

* Good: the file tree shows the layers, and the contracts are shorter and stable when a module
  is added inside a layer.
* Good: splitting a layer into its own distribution later means moving one folder.
* Bad: every import path in the backend changed once; code outside this repo that imported
  `sim_atlas.main`, `sim_atlas.models`, `sim_atlas.settings` and similar must update.
