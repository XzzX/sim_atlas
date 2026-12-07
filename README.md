[![License](https://img.shields.io/badge/License-BSD_3--Clause-blue.svg)](https://opensource.org/licenses/BSD-3-Clause)
![PyPI - backend](https://img.shields.io/pypi/v/sim-atlas?label=backend)
![PyPI - toolkit](https://img.shields.io/pypi/v/sim-atlas-toolkit?label=toolkit)
![PyPI - models](https://img.shields.io/pypi/v/sim-atlas-models?label=models)


[![ci](https://github.com/XzzX/sim_atlas/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/XzzX/sim_atlas/actions/workflows/ci.yml)

# Sim Atlas

Search and discovery platform for simulation nodes — Python functions, workflow definitions, and flowrep nodes (including pyiron_workflow's) used in scientific computing.

## Repository layout

```
sim_atlas/
├── backend/    FastAPI server (sim-atlas-backend)
├── frontend/   Search & discovery SPA, served at /
├── web_ide/    Visual workflow composer SPA, served at /ide
├── toolkit/    Client-side parser & upload library (sim-atlas-toolkit)
├── models/     Shared REST wire models (sim-atlas-models)
└── docs/       Architecture docs and ADRs
```

## How it works

1. Researchers run the **toolkit** on their machine to parse their Python packages and push node metadata to the server.
2. The **backend** stores metadata, generates AI embeddings and AI-refined docstrings on demand, and exposes a REST API and MCP tool.
3. The **frontend** and **web_ide** are React SPAs built into the backend's static directory and served by it.

## Quickstart

### 1. Start the server via `uvx`

```bash
cd <sim-atlas>
uvx --from 'sim-atlas[fastembed]' sim-atlas
```
On the first start the server will create a configuration file in the current working directory if it does not find one.
It enables semantic search with the local `fastembed` provider. For a hosted provider, install `sim-atlas[openai]` or
`sim-atlas[voyageai]` instead and set it in the configuration file. A plain `sim-atlas` install without an extra serves keyword-only search.

The API and both SPAs are now available at http://localhost:8000.

### 2. Generate an API token

Write access (uploading nodes) requires a JWT token:

```bash
cd <sim-atlas-env>
uvx --from sim-atlas sim-atlas-access-token "Your Name" "you@example.com"
export SIM_ATLAS_API_URL=http://localhost:8000/api/v1
export SIM_ATLAS_API_TOKEN=<token>
```

### 3. Upload nodes from a Python package

Load the environment with the modules you want to upload. Install the sim-atlas-toolkit into this environment. And upload the module,
naming the parsers to use in the order they should be tried:
```bash
uv pip install sim-atlas-toolkit
uv run sim-atlas-upload --parser python_function --recursive filesystem mypackage.mymodule
```
`sim-atlas-upload --list-parsers` shows the installed parsers. For flowrep workflows, install `sim-atlas-toolkit[flowrep]`
and put `--parser flowrep` before `--parser python_function`, or `python_function` takes flowrep's functions as plain ones
([ADR-0026](docs/adr/0026-explicit-parser-list-and-entry-points.md)).

### 4. Explore your newely created nodes

Head over to the webinterface and explore the nodes you uploaded:  
http://localhost:8000

## Writing a parser plugin

A parser turns one kind of Python object into a catalog node. The toolkit ships `flowrep`, `python_function` and
`python_workflow_definition`; any package can add its own. The plugin API is the module `sim_atlas_toolkit.plugin`
(the only toolkit module a parser imports) plus the wire models from `sim_atlas_models`. It is provisional while the
toolkit is 0.x: breaking changes are announced in the release notes.

### Selecting parsers

Users name the parsers to run, in order, with a repeatable `--parser` (or `upload_modules(..., parsers=[...])`).
Every object, including the children a workflow references, goes to the first parser in that order that identifies
it; an object no parser identifies is reported as `unparsed`. `sim-atlas-upload --list-parsers` shows the installed
parsers and whether they load. Order matters where parsers overlap: `python_function` accepts every function,
including flowrep's, so put more specific parsers first, e.g.
`--parser flowrep --parser python_function --parser formula`.

### A minimal plugin

A parser has a `name` and two synchronous methods, `identify` and `describe` (from
[`e2e/dummy_module`](e2e/dummy_module/src/dummy_module/plugin.py), which uploads `@formula`-decorated functions):

```python
import inspect
from collections.abc import Mapping
from typing import Any

from sim_atlas_models import ArtifactType, NodeRequest
from sim_atlas_toolkit.plugin import (
    Description,
    Enrichment,
    Identity,
    NodeDraft,
    ResolvedChild,
    apply_provenance,
    content_hash,
    parse_return_annotation,
    parse_signature,
)

from dummy_module.formulas import Formula


class FormulaParser:
    name = "formula"

    def identify(self, obj: Any) -> Identity | None:
        if not isinstance(obj, Formula):
            return None  # not mine: the next parser is asked
        source = inspect.getsource(obj.func)
        return Identity(node_id=content_hash(source), data=source)

    def describe(
        self, obj: Any, identity: Identity, children: Mapping[str, ResolvedChild]
    ) -> Description:
        func = obj.func
        signature = inspect.signature(func)
        request = NodeRequest.model_construct(
            id=identity.node_id,
            hash=identity.node_id,
            artifact_type=ArtifactType.FUNCTION,
            name=f"{func.__module__}.{func.__qualname__}",
            python_import=f"{func.__module__}.{func.__qualname__}",
            category=func.__module__.replace(".", ">"),
            keywords=["formula"],
            source_code=identity.data,
            docstring=inspect.getdoc(func) or "",
            inputs=parse_signature(signature),
            outputs=parse_return_annotation(signature),
        )
        apply_provenance(request, func.__module__)
        return Description(node=NodeDraft(request, Enrichment.FUNCTION))
```

Register it in your package's `pyproject.toml`; the entry point name must equal the parser's `name`:

```toml
[project.entry-points."sim_atlas_toolkit.parsers"]
formula = "dummy_module.plugin:FormulaParser"
```

### The rules

- **`identify` is cheap.** It runs for every collected object on every upload, before the toolkit asks the backend
  which nodes exist; anything expensive there defeats skipping what is already stored. Return `None` for objects
  that are not yours; raising counts as an error.
- **Both methods are pure.** No store, no network, no settings: the toolkit does existence checks, LLM docstring
  enrichment (chosen by `Enrichment`), validation and uploads.
- **Ids are content hashes, and must stay stable across releases.** Use `content_hash(source)` over source that
  identifies the node. A changed hash makes every server store the node again as a new one.
- **At most one node per object.** `Identity.node_id=None` marks a container that yields no node of its own;
  `describe` then returns `Description(node=None)`, optionally with execution results.
- **Children.** List referenced objects in `Identity.children` (label -> object); they go through the same parser
  list and are stored first. `describe` gets the ones that resolved as `ResolvedChild` (with their ids, for
  `uses` references) and must tolerate a missing label: omit that reference.
- `Identity.data` is yours: whatever `identify` computed that `describe` needs again.

### Testing a plugin

`sim_atlas_toolkit.testing.check_parser(parser, obj)` checks the contract for one object: that `identify` claims it
deterministically, that `describe` produces a node under the identified id (none for a container), and that the
draft validates as a `NodeRequest`. It returns the `Description` for further assertions:

```python
from sim_atlas_toolkit.testing import check_parser


def test_formula_parser():
    description = check_parser(FormulaParser(), kinetic_energy)
    assert description.node is not None
    assert description.node.request.keywords == ["formula"]
```

## Development

To work on Sim Atlas from a checkout (requires `uv` and `npm`):

```bash
scripts/setup    # install all dependencies, create the backend config
scripts/server   # backend on :8000, frontend dev server on http://localhost:5173
scripts/seed     # optional: upload sample nodes to the running backend
```

See [scripts/README.md](scripts/README.md) for all scripts.

## Use from Claude Code

Sim Atlas exposes a read-only MCP tool surface aimed at CLI coding agents, so you
can write plain Python against the catalog without leaving the terminal (see
[ADR-0019](docs/adr/0019-mcp-python-tool-surface.md)). No LLM key is needed on the
server for this path.

### 1. Register the server

```bash
claude mcp add --transport http sim-atlas http://localhost:8000/mcp/
```

Reads are public, so no token is required. Four tools become available:

| Tool | Answers |
|---|---|
| `search_functions` | "what does X?" |
| `find_by_signature` | "what returns a temperature in K?" |
| `get_function` | "how exactly do I call it, and what do I need installed?" |
| `get_workflow_source` | "show me a pipeline that uses it" |

Results come back as Python: a call signature, the exact `from ... import ...`
line, and an install hint for the distribution the function was parsed from
(PyPI and conda).

### 2. Install the skill (recommended)

The tools work on their own, but the skill tells the agent *when* to reach for
the catalog and how to handle a package that is not installed locally:

```bash
mkdir -p ~/.claude/skills
cp -r skills/sim-atlas ~/.claude/skills/
```

The `references/` directory has to come along: the skill loads its syntax guides
for flowrep and executorlib from there — `cp -r` on the whole `sim-atlas`
directory takes care of that.

Claude Code checks whether a package is importable before writing an import, and
proposes an install command matched to your project's package manager (uv, pixi,
conda or pip) for you to confirm. The server never inspects or changes your
environment. For a pipeline it asks whether you want plain Python, a flowrep
workflow or an executorlib pipeline rather than picking for you.
