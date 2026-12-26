"""The one way a package of rk loads its parts: each when it is first used."""

from __future__ import annotations

from collections.abc import Callable
from importlib import import_module
from types import ModuleType


def parts(package: str) -> Callable[[str], ModuleType]:
    """The `__getattr__` of `package`: a hook waits only for the parts it uses."""

    def load(part: str) -> ModuleType:
        """The part; a name that starts with "_" is none."""
        if part.startswith("_"):
            raise AttributeError(part)
        return import_module(f"{package}.{part}")

    return load
