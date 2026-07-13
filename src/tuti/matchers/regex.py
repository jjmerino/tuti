from __future__ import annotations

import re
from typing import Optional

from .base import Matcher


def regex(pattern: str, flags: int = 0) -> Matcher:
    """A single line where ``pattern`` matches. The span is the regex match."""
    compiled = re.compile(pattern, flags)

    def find(line: str) -> Optional[tuple[int, int]]:
        m = compiled.search(line)
        return None if m is None else (m.start(), m.end())

    return Matcher(f"a line matching /{pattern}/", find)
