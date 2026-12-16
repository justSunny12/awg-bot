"""Скрипты поставки называют в каталоге установки только то, что поставка туда кладёт.

Путь `$INSTALL_DIR/…` в `awg-bot.sh` и `install/` — либо файл или каталог дерева поставки, либо рабочее имя,
которое заводят сами скрипты (скрытые каталоги прежнего кода и окружений, окружение кода `venv`, архив выпуска
рядом с распакованной поставкой). Имя, которого в поставке нет, — ветка под условием «если лежит», которая не
исполнится никогда: так в сносе оставался вызов скрипта зоны резерва после того, как резерв ушёл из поставки.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = (ROOT / "awg-bot.sh", *sorted((ROOT / "install").glob("*.sh")), *sorted((ROOT / "install" / "lib").glob("*.sh")))
NAMED = re.compile(r"\$(?:INSTALL_DIR|\{INSTALL_DIR\})/([A-Za-z0-9_./@-]+)")
WORKING = frozenset({"venv", "awg-bot.tgz", "awg-bot.tgz.sig"})     # заводят скрипты, поставка не несёт


def _named() -> dict[str, list[str]]:
    seen: dict[str, list[str]] = {}
    for path in SCRIPTS:
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for rel in NAMED.findall(line):
                seen.setdefault(rel.rstrip("/"), []).append(f"{path.relative_to(ROOT)}:{n}")
    return seen


def test_the_scan_sees_the_known_paths():
    named = _named()
    assert "awg-bot.sh" in named and "install/awg.lock" in named and ".prev-code" in named, sorted(named)


def test_every_named_path_of_the_install_dir_is_shipped_or_working():
    missing = {rel: where for rel, where in _named().items()
               if not rel.startswith(".") and rel.split("/")[0] not in WORKING and not (ROOT / rel).exists()}
    assert missing == {}, missing
