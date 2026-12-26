"""The kit's own files in a user's repo.
files: reading and writing them: the appendix, its fields, the marked blocks
setup: rk init, add-kind, upgrade
sync: rk sync, global-rules
tiers: the tiers of the team roles
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from research_kit.scripts import loader

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.kit import (
        files,
        setup,
        sync,
        tiers,
    )


__getattr__ = loader.parts(__name__)
