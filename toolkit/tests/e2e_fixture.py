"""Import the e2e ``dummy_module`` (what ``scripts/seed`` uploads) from source.

It is not installed in the toolkit environment.
"""

import importlib
import sys
from pathlib import Path
from types import ModuleType

DUMMY_MODULE_SRC = Path(__file__).parents[2] / "e2e" / "dummy_module" / "src"


def load(module: str) -> ModuleType:
    """Import ``dummy_module.<module>``."""
    if str(DUMMY_MODULE_SRC) not in sys.path:
        sys.path.insert(0, str(DUMMY_MODULE_SRC))
    return importlib.import_module(f"dummy_module.{module}")
