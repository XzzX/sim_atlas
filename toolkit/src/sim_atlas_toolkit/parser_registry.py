"""Find parsers by name through entry points (ADR-0026).

A package registers a parser under the ``sim_atlas_toolkit.parsers`` group;
each entry point names a zero-argument callable (the class itself is fine)
returning a `Parser` whose ``name`` equals the entry point's name. Entry points
are only looked up by name, never iterated to build a default parser list.
"""

from importlib.metadata import EntryPoint, entry_points

from sim_atlas_toolkit.plugin import Parser

GROUP = "sim_atlas_toolkit.parsers"


class ParserLoadError(LookupError):
    """A parser name that is unknown or whose parser cannot be loaded."""


def available_parsers() -> dict[str, EntryPoint]:
    """Every installed parser by name, loadable or not."""
    return {ep.name: ep for ep in entry_points(group=GROUP)}


def load_parser(name: str) -> Parser:
    """Instantiate the parser registered as *name*."""
    available = available_parsers()
    if name not in available:
        raise ParserLoadError(
            f"unknown parser {name!r}; available parsers: "
            + ", ".join(sorted(available))
        )
    entry_point = available[name]
    try:
        factory = entry_point.load()
    except ImportError as exc:
        raise ParserLoadError(
            f"parser {name!r} is installed but cannot be loaded: {exc}"
            + _install_hint(entry_point)
        ) from exc
    parser: Parser = factory()
    if parser.name != name:
        raise ParserLoadError(
            f"entry point {name!r} yields a parser named {parser.name!r}"
        )
    return parser


def _install_hint(entry_point: EntryPoint) -> str:
    """Point at the extra named like the parser, if its distribution has one."""
    dist = entry_point.dist
    if dist is None:
        return ""
    extras = dist.metadata.get_all("Provides-Extra") or []
    if entry_point.name not in extras:
        return ""
    return f": install {dist.name}[{entry_point.name}]"
