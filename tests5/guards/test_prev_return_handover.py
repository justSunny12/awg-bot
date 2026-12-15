"""Передача исполнения в awg-bot.sh: пока лежит журнал возврата, любую команду исполняет копия рядом с ним.

Блок передачи — договор между версиями: прежняя версия на месте отдаёт исполнение версии, которая записала
журнал. Поэтому он стоит выше первой строки чтения частей install/lib (их на месте в окне подмены кода может
не быть или они другой версии) и называет ровно два пути под каталогом состояния службы хоста — журнал
`prev-return` и скрипт исполнителя `prev-return.run/awg-bot.sh`; ни пути, ни их смысл в 5.x не меняются.

Цена ошибки: блок ниже чтения частей — скрипт падает на частях, которых нет, и возврат, оборванный посреди
подмены кода, не доводится; другие пути — версия 5.x, пришедшая позже, своих журналов не узнаёт.
"""
from __future__ import annotations

import re

import pytest

from tests5.kit.shell import LIB_DIR, SCRIPT

pytestmark = pytest.mark.unit

_EXEC = re.compile(r'^\s*exec "\$\{BASH:-bash\}" "\$PREV_RETURN_RUN/awg-bot\.sh" "\$@"$', re.M)


def _line(text: str, pattern: str) -> int:
    m = re.search(pattern, text, re.M)
    assert m, f"нет строки {pattern}"
    return text.count("\n", 0, m.start())


def test_the_handover_stands_above_the_first_read_of_the_parts():
    text = SCRIPT.read_text(encoding="utf-8")
    found = list(_EXEC.finditer(text))
    assert len(found) == 1, "блок передачи не найден или не один"
    at = text.count("\n", 0, found[0].start())
    assert at < _line(text, r'^\. "\$SELF_DIR/install/lib/'), "блок передачи ниже чтения частей"
    assert _line(text, r'^SELF_DIR=') < at, "блок передачи выше SELF_DIR"


def test_the_handover_names_the_two_paths_of_the_contract():
    text = SCRIPT.read_text(encoding="utf-8")
    for part in LIB_DIR.glob("*.sh"):
        assert not re.search(r"^\s*PREV_RETURN(_RUN)?=", part.read_text(encoding="utf-8"), re.M), part.name
    assert re.findall(r'^PREV_RETURN="([^"]*)"', text, re.M) == ["$UPDATE_ROOT_DIR/prev-return"]
    assert re.findall(r'^PREV_RETURN_RUN="([^"]*)"', text, re.M) == ["$UPDATE_ROOT_DIR/prev-return.run"]
    block = re.search(r"^PR_SELF_RUN=0\b.*?^fi$", text, re.S | re.M)
    assert block and _EXEC.search(block.group(0)), "блок передачи не узнан"
    assert _line(text, r"^PREV_RETURN_RUN=") < text.count("\n", 0, block.start())
    body = block.group(0)
    assert '-f "$PREV_RETURN"' in body and '"$SELF_PATH" -ef "$PREV_RETURN_RUN/awg-bot.sh"' in body, body
