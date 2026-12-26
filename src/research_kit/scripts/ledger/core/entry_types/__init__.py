"""What a task, a decision, a debt, a stage are (the metamodel).
The ledger of a project is the model.

  naming       next number, finding an entry by its name
  status       which state is shown
  stage        stages, who holds them, the planned order
  basis        what rests on what ("check again"), the reason of a task
  wording      "replaces D-5" read out of a text
  corrections  your corrections
  fold         what a change does for one type only
  questions    what the rules ask without reading every entry, in words
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from research_kit.scripts import loader

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.ledger.core.entry_types import (
        basis,
        corrections,
        fold,
        naming,
        questions,
        stage,
        status,
        wording,
    )


__getattr__ = loader.parts(__name__)
