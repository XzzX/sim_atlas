# Software Architecture Document
## Sim Atlas — Simulation Node Search & Discovery Platform

**Version:** 0.2  
**Status:** Active  
**Date:** 2026-04-02

---

## 1. Overview

Sim Atlas is a search and discovery platform for simulation nodes — Python functions, workflow definitions, and flowrep nodes (including pyiron_workflow's) used in scientific computing. Users parse their locally installed Python packages or modules using the **toolkit** client library, then push the extracted metadata to a central server where it becomes searchable by all users via a **React search frontend**.

The system is structured as a **monorepo** containing six sub-packages: `backend`, `frontend`, `web_ide`, `toolkit`, `models` and `api_schema`. `models` (`sim-atlas-models`) holds the Pydantic wire schema that `backend` and `toolkit` share; it is released in lockstep with both and pinned exactly (ADR-0024). `api_schema` (`sim-atlas-api-schema`, a private npm package) holds the zod schemas the two web apps validate responses with. They are generated from the backend's OpenAPI schema and committed, so Pydantic stays the only definition: change the model, run `scripts/gen-api-schema`, commit the result; CI fails when the committed output is stale (ADR-0027).

---

## 2. Goals & Non-Goals

**Goals**
- Enable fast, faceted search over simulation node metadata (name, docstring, inputs/outputs with physical units and quantities)
- Support semantic search via AI-generated embeddings
- Never execute arbitrary user-provided code on the server
- Keep the server stateless with respect to parsing logic
- Expose a read-only, Python-shaped MCP tool surface for CLI coding agents (ADR-0019)
- Provide a visual drag-and-drop workflow composer

**Non-Goals**
- Code execution or sandboxing on the server
- Version control or diff tracking of parsed codebases
- Freshness guarantees — upstream source changes are silently stale (see ADR-0012)
- Multi-tenancy (writes are authenticated but reads are public for v0.1)

---

## 3. Repository Layout

```
sim_atlas/
├── backend/          Python package: sim-atlas-backend (FastAPI server)
├── frontend/         React SPA: keyword & semantic search portal
├── web_ide/          React SPA: visual workflow composer
├── toolkit/          Python package: sim-atlas-toolkit (parser + upload client)
├── models/           Python package: sim-atlas-models (shared wire models)
├── api_schema/       npm package: sim-atlas-api-schema (generated zod schemas, private)
└── docs/             Architecture docs, ADRs
```

The frontend and web_ide build artefacts are served as static files by the backend (see §4.2), producing a single deployable unit.

---

## 4. System Components

```mermaid
flowchart TD
    subgraph RM["Researcher's Machine"]
        T["sim-atlas-toolkit<br/>· Inspects Python env (inspect API)<br/>· plain functions, flowrep nodes,<br/>  workflow definitions<br/>· Serialises NodeRequest JSON"]
    end

    subgraph SRV["Server"]
        B["FastAPI Backend<br/>· JWT auth for write endpoints<br/>· CRUD for nodes<br/>· Keyword & semantic search<br/>· On-demand embedding endpoint<br/>· Read-only MCP tool surface<br/>· Serves frontend & web_ide SPAs"]
        FS["FileSystemStorage<br/>· In-memory dict[id→NodeMetadata]<br/>· Persisted as artifacts.json<br/>· Embeddings: gzip+base64 numpy array"]
        subgraph AI["External AI Services"]
            V["VoyageAI<br/>voyage-code-3<br/>(embeddings)"]
            L["OpenAI-compatible LLM<br/>(configurable URL)<br/>(docstring refinement)"]
        end
    end

    F["React Frontend  /<br/>· Keyword search<br/>· Semantic search<br/>· Faceted filter<br/>· NodeCard view"]
    W["Web IDE  /ide<br/>· Drag-drop canvas<br/>· ReactFlow + dagre<br/>· Import/export<br/>  PythonWorkflowDefinition JSON"]
    C["CLI coding agent<br/>(Claude Code)<br/>· search_functions<br/>· find_by_signature<br/>· get_function<br/>· get_workflow_source"]

    T -->|"POST /api/v1/nodes  (JWT)"| B
    B --> FS
    B -->|"REST API"| F
    B -->|"REST API"| W
    B -->|"MCP  /mcp  (read-only)"| C
```

The CLI coding agent is a *second*, independent AI surface: the backend hands it
Python (signature, import line, install hint) and it owns the local environment —
checking what is importable and proposing installs itself. See
ADR-0019.

---

## 5. Data Flow

### Upload Flow

```mermaid
sequenceDiagram
    actor R as Researcher
    participant T as sim-atlas-toolkit
    participant L as LLM (optional)
    participant B as Backend (FastAPI)
    participant S as FileSystemStorage

    R->>T: upload_modules(modules, parsers=[...])
    T->>T: first parser in list order identifies each object:<br/>id = SHA-256(source_code) + child objects
    T->>B: POST /api/v1/nodes/exists (one batch per level)
    B-->>T: the ids already stored
    Note over T: a stored node and its whole subtree<br/>are skipped: no LLM, no upload
    loop each missing node, children first
        T->>T: parser describes it as a NodeRequest
        opt llm_docstrings != no
            T->>L: generate/refine docstring from source (+ dataflow graph for workflows)
            L-->>T: docstring
        end
        T->>B: POST /api/v1/nodes (x-api-key: JWT)
        B->>B: validate JWT → extract creator
        B->>B: compose_node: id = request.id or<br/>SHA-256(source_code)
        B->>S: create_node(NodeMetadata)
        alt id already exists
            S-->>B: raise NodeAlreadyExistsError
            B-->>T: 409 Conflict (existing node)
        else hash already exists (different id)
            S-->>B: raise NodeDuplicateError
            B-->>T: 409 Conflict (existing node)
        else new node
            S->>S: update in-memory dict
            S->>S: flush to artifacts.json
            B-->>T: 201 Created (NodeResponse)
        end
    end
```

Parsers are pure (`identify`/`describe`); the toolkit's pipeline does all store I/O
([ADR-0025](adr/0025-two-phase-parser-pipeline.md)). The parsers and their order are given
explicitly ([ADR-0026](adr/0026-explicit-parser-list-and-entry-points.md)).

### Search Flow

```mermaid
sequenceDiagram
    actor U as User
    participant F as React Frontend
    participant B as Backend (FastAPI)
    participant S as FileSystemStorage
    participant E as Embedding Provider<br/>(fastembed local, or<br/>OpenAI/VoyageAI API)

    U->>F: enter query + set facet filters
    F->>B: POST /api/v1/search {query, filter, mode, semantic, page, limit}
    Note over B: mode defaults to hybrid,<br/>or keyword when semantic == false
    alt mode == keyword
        B->>S: search(): apply NodeFilter → keyword leg
        S-->>B: sorted, paginated SearchResults
    else mode == substring
        B->>S: search_substring(): substring leg → apply NodeFilter
        S-->>B: sorted, paginated SearchResults
    else mode == semantic
        B->>E: create_embedding(query, input_type="query")
        E-->>B: query vector
        B->>S: search_semantic(): apply NodeFilter → semantic leg
        S-->>B: sorted, paginated SearchResults
    else mode == hybrid → search_hybrid()
        alt no query
            B->>S: fall back to search() (filtered set, unranked)
            S-->>B: paginated SearchResults
        else
            opt embeddings_enabled
                B->>E: create_embedding(query, input_type="query")
                E-->>B: query vector
            end
            B->>S: apply NodeFilter once, then rank with every leg that runs
            Note right of S: substring leg: name/import substring,<br/>tier (prefix > word start > inside name > import)<br/>then coverage<br/>keyword leg: best-field score per term<br/>(exact, prefix and near-spelling matches)<br/>semantic leg: cosine similarity<br/>(nodes with an embedding only)
            S->>S: weighted RRF (search/fusion.py): Σ w·1/(60+rank)<br/>ties share a rank; weights renormalised per node,<br/>so an unembedded node is fused as if<br/>the semantic leg had not run
            S-->>B: sorted, paginated SearchResults
        end
    end
    B-->>F: ScoredSearchResponse (ScoredSearchItem[])
    F->>U: render NodeCard components
```

---

*End of document.*