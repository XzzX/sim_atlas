# backend

FastAPI REST API with MCP tool exposure and embeddings.

## Commands

```bash
uv run pytest                           # run tests
uv run coverage run -m pytest           # run tests with coverage
uv run ruff check .                     # lint
uv run ruff format --check .            # check formatting
uv run pyright                          # type-check (strict mode)
uv run lint-imports                     # check the import layer contracts (ADR-0029)
```

## Layout

`src/sim_atlas/` is split into layers; each may import only the layers below it, and `uv run lint-imports` enforces this (ADR-0029):

```
cli/       entry points: sim-atlas, sim-atlas-access-token
server/    the FastAPI app; `sim_atlas.server:app` is its public import path
           main.py (app, lifespan), api/, mcp/, security, dependencies, static_files, settings
storage/   StorageInterface, FileSystemStorage, workflow graph
search/    keyword, substring, semantic, fusion, embedding, queries (search request/response models)
domain/    records (stored models), type_utils, node_text, exceptions
static/    built frontend and web IDE (scripts/build), served by server/static_files.py
```

## Key Patterns

- **Storage**: always interact via `storage_interface.py` (`StorageInterface`), never directly via `file_system_storage.py`; use `create_storage(path, embedding_config)` (also in `storage_interface.py`) to instantiate the backend; it never reads settings
- **Dependency injection**: use `Depends()` for storage (`get_storage` in `server/dependencies.py`) and auth (`get_current_user` in `server/security.py`); settings are NOT injected via `Depends()` — call `load_settings()` directly (it is `lru_cache`-cached), and only from `server/` and `cli/`, never at import time or from `storage/`, `search/` or `domain/`
- **Models**: Pydantic v2. The wire schema shared with the toolkit (`NodeRequest` API write input, `NodeResponse` API read output, `Annotation`/`Reference` and their `…Response` counterparts, `Wf*`, execution results) lives in the `sim-atlas-models` package; import it from `sim_atlas_models`. Backend-only models: `domain/records.py` holds `NodeMetadata` (internal storage schema, extends `NodeResponse`) and `ExecutionResultMetadata`; `search/queries.py` holds the search/filter/suggest models. `NdArray` is a custom Pydantic type for gzip-compressed numpy arrays (embeddings). Request models forbid server-owned fields (ADR-0024); `compose_node`/`compose_execution_result` build the stored record from the request dump. Derived fields (`used_by`, `connections`, reference `artifact_type`) are never stored: `strip_derived` clears them on every write and load, `WorkflowGraph.hydrate` fills them on every node storage hands out (including create/update results and conflict errors); both share one helper in `storage/workflow_graph.py`
- **Auth**: JWT tokens carried in `x-api-key` header; `get_current_user` dependency enforces auth on write routes; read routes are public
- **MCP**: served via FastMCP from the `server/mcp/` package, mounted at `/mcp` in `server/main.py`; a curated, read-only surface of four Python-vocabulary tools (`search_functions`, `find_by_signature`, `get_function`, `get_workflow_source`) aimed at CLI coding agents, decoupled from the REST routes rather than auto-derived from them (ADR-0019). Output is Python-shaped — a call signature, an import line and an install hint — rendered by `server/mcp/_format.py`; never add a write tool.
- **Embeddings**: `search/embedding.py` (providers: fastembed, openai, voyageai, each an optional extra imported lazily); takes an `EmbeddingConfig` argument and never reads settings; raises `AINotConfiguredError` (from `domain/exceptions.py`) when the config is incomplete or the extra is missing. `FileSystemStorage` likewise takes `embedding_config` in its constructor; only `Settings.embedding_config()` maps settings to it, and the lifespan in `server/main.py` passes it to `create_storage()`
- **Config**: all settings via `server/settings.py` (`pydantic-settings`); loaded from TOML files at `/etc/sim_atlas_config.toml`, `~/.sim_atlas_config.toml`, or `.sim_atlas_config.toml`; never hardcode secrets or URLs
- **CLI**: entry points live in `cli/` (`server.py` starts the server, `token.py` issues JWT tokens)

## Libraries

- **pydantic**: [Documentation](https://pydantic.dev/docs/validation/latest/llms.txt)
- **pydantic-settings**: [Documentation](https://pydantic.dev/docs/validation/latest/llms.txt)

## Think Before Coding

**Don't assume. Don't hide confusion. Surface tradeoffs.**

Before implementing:
- State your assumptions explicitly. If uncertain, ask.
- If multiple interpretations exist, present them - don't pick silently.
- If a simpler approach exists, say so. Push back when warranted.
- If something is unclear, stop. Name what's confusing. Ask.

## Simplicity First

**Minimum code that solves the problem. Nothing speculative.**

- No features beyond what was asked.
- No abstractions for single-use code.
- No "flexibility" or "configurability" that wasn't requested.
- No error handling for impossible scenarios.
- If you write 200 lines and it could be 50, rewrite it.

Ask yourself: "Would a senior engineer say this is overcomplicated?" If yes, simplify.

## Surgical Changes

**Touch only what you must. Clean up only your own mess.**

When editing existing code:
- Don't "improve" adjacent code, comments, or formatting.
- Don't refactor things that aren't broken.
- Match existing style, even if you'd do it differently.
- If you notice unrelated dead code, mention it - don't delete it.

When your changes create orphans:
- Remove imports/variables/functions that YOUR changes made unused.
- Don't remove pre-existing dead code unless asked.

The test: Every changed line should trace directly to the user's request.

## Code Quality — Write It Right First Time

**Run `uv run ruff check . && uv run ruff format --check . && uv run pyright && uv run lint-imports` before declaring done. Fix all errors before moving on.**

### Type safety (Pyright strict)
- Annotate every function parameter and return type — no implicit `Any`.
- Use `X | Y` union syntax (Python 3.10+), never `Optional[X]` or `Union[X, Y]`.
- Prefer `X | None` over wrapping in `Optional`.
- Use `list[X]`, `dict[K, V]`, `tuple[X, ...]` (lowercase), not `List`, `Dict`, `Tuple` from `typing`.
- Only import from `typing` what has no builtin equivalent: `TypeVar`, `Protocol`, `TypedDict`, `Literal`, `overload`, `cast`, `TYPE_CHECKING`.
- Narrow types explicitly with `isinstance` checks or `assert` before use; don't cast blindly.
- Never use `# type: ignore` without a specific error code and a comment explaining why.

### Ruff lint rules enforced (see pyproject.toml)
- **UP**: use modern Python syntax — `X | Y`, `type` aliases, `match` where appropriate.
- **I**: imports are sorted — stdlib → third-party → local, one blank line between groups.
- **F**: no unused imports or variables; remove them (don't comment them out).
- **B**: no mutable default arguments, no `assert` in production logic.
- **SIM**: simplify boolean returns, `if`/`else` chains, and `with` blocks.
- **C4**: prefer comprehensions over `map`/`filter`; avoid unnecessary `list()` wrapping.
- **ERA**: no commented-out code.
- **PL**: Pylint rules — avoid too-many-branches, too-many-return-statements, etc.

### Formatting (ruff format)
- 88-character line limit (E501 is ignored so long lines won't error, but keep them readable).
- Use double quotes for strings.
- Trailing commas in multi-line collections.

## Goal-Driven Execution

**Define success criteria. Loop until verified.**

Transform tasks into verifiable goals:
- "Add validation" → "Write tests for invalid inputs, then make them pass"
- "Fix the bug" → "Write a test that reproduces it, then make it pass"
- "Refactor X" → "Ensure tests pass before and after"

For multi-step tasks, state a brief plan:
```
1. [Step] → verify: [check]
2. [Step] → verify: [check]
3. [Step] → verify: [check]
```

Strong success criteria let you loop independently. Weak criteria ("make it work") require constant clarification.
