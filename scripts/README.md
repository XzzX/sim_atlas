# scripts

Scripts folder following [Scripts to Rule Them All](https://github.blog/engineering/scripts-to-rule-them-all/):
one entry point per task, used the same way by developers, CI, the devcontainer and
coding agents. Every script can be run from any directory.

| Script | What it does |
|---|---|
| `scripts/bootstrap` | Installs or updates all dependencies: `uv sync --all-extras` in `backend/`, `uv sync` in `toolkit/`, `npm ci` in `api_schema/`, `frontend/`, `web_ide/` and `e2e/`. Safe to re-run; run it after pulling. |
| `scripts/setup` | First-time setup: runs `bootstrap`, then writes `backend/.sim_atlas_config.toml` with a generated JWT secret if no config file exists. |
| `scripts/server` | Starts the backend on :8000 and the frontend dev server on :5173 (proxies `/api` and `/ide` to the backend). Stops both on Ctrl+C or when either one dies. |
| `scripts/server --static` | Runs `build`, then serves the API and both web apps from the backend on :8000, as in production. |
| `scripts/build` | Builds `frontend/` and `web_ide/` into `backend/src/sim_atlas/static/`. Run it before `uv build` so the backend package includes both web apps. |
| `scripts/gen-api-schema` | Regenerates `api_schema/` (the zod schemas of the REST API used by `frontend/` and `web_ide/`) from the backend's Pydantic models: writes `api_schema/openapi.json` from the app in-process, then runs the generator into `api_schema/src/gen/`. Run it after changing a model and commit the result; CI fails when it is stale (ADR-0027). |
| `scripts/seed` | Uploads the `e2e/dummy_module` fixture to a running backend through the real toolkit CLI (6 nodes, including a workflow with execution results and one from `dummy_module`'s own parser plugin). Extra arguments go to `sim-atlas-upload`; `SIM_ATLAS_API_URL` overrides the default `http://127.0.0.1:8000/api/v1`. |
| `scripts/upgrade` | Upgrades all dependencies within the ranges in `pyproject.toml`/`package.json` (`uv lock --upgrade`, `npm update`, `npm audit fix`), reinstalls, then runs `uv audit` and `npm audit`. Exits 1 if vulnerabilities remain; those need a major-version bump, which is left to you. Review the lock files, run the tests, and commit. |
| `scripts/release <patch\|minor\|major\|X.Y.Z>` | Bumps both Python packages to the same version, commits, tags `vX.Y.Z` and, after you confirm, pushes. The tag triggers [`release.yml`](../.github/workflows/release.yml), which builds and publishes both packages to PyPI and creates a GitHub release. Requires a clean `main` that matches `origin/main`. |

## Getting started

```bash
scripts/setup    # once
scripts/server   # http://localhost:5173
scripts/seed     # in a second terminal, to get some sample data
```

## Releasing

```bash
scripts/release patch   # or minor, major, or an exact version
```

Nothing is built or published on your machine. The release workflow builds the web apps
and both packages on a clean GitHub runner, checks that the tag matches both package
versions, and publishes to PyPI with
[trusted publishing](https://docs.pypi.org/trusted-publishers/), so no PyPI token is needed.
Once PyPI publishing succeeds, it creates a GitHub release for the tag with the built
packages attached and notes generated from the merged PRs since the previous tag.

If you answer "no" at the push prompt, the commit and tag stay local; the script prints
how to undo them.

## Requirements

`uv` and `npm` (Node 24) must be on `PATH`; the scripts do not install them.
The devcontainer installs `uv` and runs `scripts/setup` automatically.

## Not provided

`update`, `test`, `cibuild` and `console` from the original pattern are left out on
purpose. The backend has no database migrations, so `update` would be the same as
`bootstrap`, and each package already runs its own lint and test commands (see the
`CLAUDE.md` files and `.github/workflows/`).
