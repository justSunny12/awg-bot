"""Сторож маяка совместимости: `awgbot/core/compat.py` читают построчно скрипты
поставки и скрипты уже установленных версий, а код берёт константы из
`awgbot/common/compat.py`. Разойдись значения — скрипт пропустит обновление,
которое код потом откажется принять (или наоборот)."""
from __future__ import annotations

import pathlib
import re

import pytest

from awgbot.common import compat

pytestmark = pytest.mark.unit

ROOT = pathlib.Path(__file__).resolve().parents[2]
BEACON = ROOT / "awgbot" / "core" / "compat.py"
# те же выражения, что в install/lib/update.sh и install/awg-bot-install.sh
LINE = r'^{name} *= *"([0-9][0-9.]*)".*$'


def _beacon(name: str) -> list[str]:
    return re.findall(LINE.format(name=name), BEACON.read_text(encoding="utf-8"), flags=re.M)


@pytest.mark.parametrize("name", ["COMPAT_FLOOR", "UPDATE_FROM"])
def test_beacon_equals_common(name):
    found = _beacon(name)
    assert found == [getattr(compat, name)], f"{name}: маяк {found} ≠ common {getattr(compat, name)!r}"


def test_beacon_has_no_code():
    """Маяк — две константы и описание: ни импортов, ни функций. Его читают
    `sed`-ом, и всё, что сверх констант, там только разойдётся с common."""
    import ast
    tree = ast.parse(BEACON.read_text(encoding="utf-8"))
    kinds = [type(n).__name__ for n in tree.body]
    assert kinds == ["Expr", "Assign", "Assign"], kinds


def test_scripts_read_the_beacon_path():
    """Скрипты поставки читают именно маяк: путь в них — прежний."""
    for rel in ("install/lib/update.sh", "install/awg-bot-install.sh"):
        assert "awgbot/core/compat.py" in (ROOT / rel).read_text(encoding="utf-8"), rel
