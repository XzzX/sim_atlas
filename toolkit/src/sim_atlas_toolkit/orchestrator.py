import asyncio
import contextlib
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from sim_atlas_toolkit.collector import collect_objects
from sim_atlas_toolkit.context import ParseContext
from sim_atlas_toolkit.http_node_store import HttpNodeStore
from sim_atlas_toolkit.node_store import (
    EmbeddingNotConfiguredError,
    NodeStore,
    NodeStoreError,
)
from sim_atlas_toolkit.parser_registry import load_parser
from sim_atlas_toolkit.pipeline import run_pipeline
from sim_atlas_toolkit.plugin import Parser
from sim_atlas_toolkit.settings import ToolkitSettings

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ModuleUploadResult:
    """Per-module outcome of `upload_modules`."""

    module: str
    created: int
    existing: int
    errors: int
    unparsed: int
    """Objects, children included, that no parser identified."""


async def _upload_modules_async(  # noqa: PLR0913
    settings: ToolkitSettings,
    modules: list[str],
    *,
    parsers: Sequence[Parser],
    recursive: Literal["no", "import", "filesystem"] = "no",
    module_allowlist: list[str] | None = None,
    concurrency: int = 10,
    store: NodeStore | None = None,
) -> list[ModuleUploadResult]:
    if concurrency < 1:
        raise ValueError("concurrency must be >= 1")
    # A caller-supplied store belongs to the caller and stays open; a store
    # created here is closed when the upload finishes.
    owned = (
        contextlib.nullcontext(store)
        if store is not None
        else HttpNodeStore(settings.api_url, settings.api_token)
    )
    async with owned as active:
        ctx = ParseContext(settings=settings, store=active)
        return await _upload(
            ctx, modules, parsers, recursive, module_allowlist, concurrency
        )


async def _upload(  # noqa: PLR0913
    ctx: ParseContext,
    modules: list[str],
    parsers: Sequence[Parser],
    recursive: Literal["no", "import", "filesystem"],
    module_allowlist: list[str] | None,
    concurrency: int,
) -> list[ModuleUploadResult]:
    seeds = {
        module: collect_objects(
            module, recursive=recursive, module_allowlist=module_allowlist
        )
        for module in modules
    }
    for module, objects in seeds.items():
        logger.info("Collected %d objects from %s", len(objects), module)

    # One run for all modules, so a node they share is handled once.
    groups = await run_pipeline(seeds, parsers, ctx, concurrency=concurrency)

    if ctx.settings.embed:
        try:
            await ctx.store.trigger_embed()
            logger.info("Triggered embedding of newly uploaded nodes")
        except EmbeddingNotConfiguredError:
            logger.warning(
                "Skipped embedding: backend has no embedding provider configured"
            )
        except NodeStoreError as exc:
            logger.warning(f"Embedding request failed: {exc}")
        except Exception:
            logger.exception("Failed to trigger embedding")

    return [
        ModuleUploadResult(
            module=module,
            created=groups[module].created,
            existing=groups[module].existing,
            errors=groups[module].errors,
            unparsed=groups[module].unparsed,
        )
        for module in modules
    ]


def upload_modules(  # noqa: PLR0913
    settings: ToolkitSettings,
    modules: list[str],
    *,
    parsers: Sequence[Parser | str],
    recursive: Literal["no", "import", "filesystem"] = "no",
    update_existing: bool = False,
    module_allowlist: list[str] | None = None,
    concurrency: int = 10,
    store: NodeStore | None = None,
) -> list[ModuleUploadResult]:
    """Upload every object collected from *modules* and what they reference.

    *parsers* are asked in this order for every object, children included;
    the first that identifies it wins (ADR-0026). A name is looked up among
    the installed parsers. *update_existing* is accepted but has no effect yet.
    """
    if not parsers:
        raise ValueError("upload_modules needs at least one parser")
    resolved = [load_parser(p) if isinstance(p, str) else p for p in parsers]

    async def run() -> list[ModuleUploadResult]:
        try:
            return await _upload_modules_async(
                settings,
                modules=modules,
                parsers=resolved,
                recursive=recursive,
                module_allowlist=module_allowlist,
                concurrency=concurrency,
                store=store,
            )
        finally:
            # The event loop ends with this call. Release the caller's store
            # from it; the store stays usable for the next call.
            if store is not None:
                await store.aclose()

    return asyncio.run(run())
