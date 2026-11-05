"""version.py — номер версии поставки для частей.

Единственный вход к корневому `awgbot/__version__.py`: его построчно читают
скрипты выпуска, поэтому он остаётся в корне пакета, а части берут номер
отсюда.
"""
from __future__ import annotations

import re

_SEMVER_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:\.(\d+))?$")


def current() -> str:
    """Версия поставки, как в теге выпуска без ведущего «v»."""
    from awgbot import __version__ as root
    return str(root.__version__)


def parse(tag: str) -> tuple[int, ...] | None:
    """'v1.2.0'|'1.2.0' → (1,2,0); 'v1.2.0.3' → (1,2,0,3); иначе None.

    Четвёртая цифра — хотфикс поверх выпущенной версии. Кортежи разной длины
    Python сравнивает как надо: (1,2,0) < (1,2,0,3) < (1,2,1), — дополнять
    нулём нельзя, иначе 1.2.0 и 1.2.0.0 стали бы одним и тем же, и бот на
    хотфиксе считал бы себя базовой версией.
    """
    m = _SEMVER_RE.match(tag.strip())
    if not m:
        return None
    head = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    return head + (int(m.group(4)),) if m.group(4) else head
