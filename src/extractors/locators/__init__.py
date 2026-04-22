"""URL → identifier locators, one per publisher family."""

from .nature_locator import NatureLocator
from .cell_locator import CellLocator
from .sciencedirect_locator import ScienceDirectLocator
from .science_locator import ScienceLocator
from .oup_locator import OupLocator
from .biorxiv_locator import BiorxivLocator
from .arxiv_locator import ArxivLocator
from .generic_doi_locator import GenericDoiLocator

__all__ = [
    'NatureLocator',
    'CellLocator',
    'ScienceDirectLocator',
    'ScienceLocator',
    'OupLocator',
    'BiorxivLocator',
    'ArxivLocator',
    'GenericDoiLocator',
]
