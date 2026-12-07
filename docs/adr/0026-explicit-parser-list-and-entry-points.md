---
status: accepted
date: 2026-12-07
deciders: Sebastian Eibl
scope: toolkit
---

# Explicit, ordered parser list; entry points for lookup only

## Context and Problem Statement

More than one parser can claim the same object. `flowrep` claims every plain function that
`flowrep.parse_atomic` accepts, and `python_function` claims every function, including flowrep's
`@atomic` and `@workflow` objects. Which parser handles an object therefore decides what lands in
the catalog: a flowrep function node with flowrep's port labels, or a plain Python function node.

Until now the toolkit tried its parsers in the order their modules registered themselves at
import time. That order was hard-coded in `parsers/__init__.py`, invisible to users, and closed
to other packages: aiflow, for example, moves its parser into its own repository and needs a way
to plug it in. How should the toolkit decide which parsers run, and in which order?

## Considered Options

* Priorities: every parser declares a number; the highest priority wins
* Registration order: parsers register through entry points and run in the order they are found
* A mandatory, ordered parser list given by the user; entry points only to look parsers up by name

## Decision Outcome

Chosen option: **a mandatory, ordered parser list; entry points for lookup only**.

* `upload_modules(..., parsers=[...])` and the CLI's repeatable `--parser NAME` are required.
  An empty list is an error. Parsers are asked in list order; the first that identifies an object
  wins.
* Children go through the same list. A child that no parser identifies is reported with a
  warning and counted as `unparsed`; its parent is described without it.
* Packages register parsers in the `sim_atlas_toolkit.parsers` entry point group. Each entry
  point names a zero-argument callable returning a `Parser` whose `name` equals the entry point's
  name. `sim_atlas_toolkit.parser_registry` looks entry points up by name (`load_parser`) and
  lists them (`available_parsers`, `--list-parsers`). It never iterates them to build a default
  list.
* The toolkit registers its built-ins the same way: `python_function`,
  `python_workflow_definition` and `flowrep`.

### Consequences

* Good, because what gets uploaded, and as what, follows from the command line alone. Choosing
  between `flowrep` and `python_function` for plain functions is the user's decision.
* Good, because external packages add parsers without changing the toolkit.
* Good, because an installed parser that cannot be imported (a missing extra) fails at lookup
  with the reason, not silently.
* Bad, because every invocation has to name its parsers; there is no default. `--list-parsers`
  and the error for a missing `--parser` both show what is available.
* Bad, because a wrong order quietly changes results: `python_function` before `flowrep` turns
  flowrep workflows into plain function nodes.

## Pros and Cons of the Options

### Priorities

* Good, because no configuration is needed for the common case.
* Bad, because there is no shared scale: independent authors cannot know which number puts their
  parser before or after another package's, and two equal priorities still need a tie-break.
* Bad, because the outcome still depends on which packages happen to be installed.

### Registration order

* Good, because no configuration is needed.
* Bad, because the iteration order of entry points is not defined, so the same environment can
  yield different catalogs.

### Mandatory ordered list, entry points for lookup (chosen)

* Good, because the order is explicit and reproducible.
* Good, because entry points stay a discovery mechanism, which is all they define.
* Bad, because the user must know which parsers they need (see Consequences).
