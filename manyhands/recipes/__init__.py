"""The fixed ways of splitting a request.

The model reads and words. Code splits, counts, calculates, merges and checks. No recipe asks the
model whether its own answer is right.
"""

from .base import Task, direct, show
from .calculate import calculate
from .choose import run
from .each import each
from .parts import parts
from .read import read
from .rewrite import rewrite
from .table import tables

__all__ = ["Task", "run", "direct", "calculate", "each", "parts", "read", "rewrite", "tables", "show"]
