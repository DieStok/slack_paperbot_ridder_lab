"""LinkSource ABC."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Optional, Tuple

from ...diagnostics import ChainTrace
from ...models.paper_metadata import PaperMetadata
from ..patterns import ClassifiedLink


class LinkSource(ABC):
    """One tier in the Code & Data source chain."""

    name: str = 'unknown'

    @abstractmethod
    def find(
        self,
        meta: PaperMetadata,
        trace: ChainTrace,
    ) -> Tuple[Optional[str], list[ClassifiedLink]]:
        """Return (source-name-on-hit, list-of-classified-links).

        - `source-name-on-hit` is `self.name` when we found something, None
          otherwise. Used to populate `ChainTrace.code_data_source`.
        - The list is empty when the tier didn't fire or had no hits. Each
          `ClassifiedLink` contributes `raw_text` the source saw so the
          heuristic labeler has something to scan — the source stashes it
          into `ClassifiedLink.original_url`'s neighborhood via its own
          mechanism (see concrete implementations).
        """
        raise NotImplementedError
