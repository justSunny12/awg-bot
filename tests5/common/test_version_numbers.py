"""Выпуск или линия числами для сравнения — `common.version.numbers`, одна на все сравнения линий и выпусков агента.

Края, которые прежние разборы трёх мест решали по-разному, решены одним правилом: только `[v]X.Y.Z[.P]` из цифр
ASCII, иначе — пусто (меньше любого выпуска). Для формы выпуска итог тот же, что у каждого прежнего разбора.

Цена ошибки: два конца канала по-разному отвечают «кто новее» — шлюз просит обновить сервер, а сервер — шлюз;
сопряжение с выпуском не по форме проходит сверку линии; ступень обновления шлюза сравнивается не с той целью.
"""
from __future__ import annotations

import re

import pytest

from awgbot.common.version import numbers


# прежние правила трёх мест — как они стояли до общего разбора (эталон для формы выпуска)
def _join(text: str) -> tuple[int, ...]:
    try:
        return tuple(int(x) for x in str(text).split("."))
    except ValueError:
        return ()


_VER = re.compile(r"[0-9]{1,4}(\.[0-9]{1,4}){2,3}")


def _channel(text: str) -> tuple[int, ...]:
    return tuple(int(x) for x in text.split(".")) if _VER.fullmatch(text) else ()


def _update(text: object) -> tuple[int, ...]:
    raw = str(text or "").strip().removeprefix("v")
    try:
        got = tuple(int(x) for x in raw.split(".")) if raw else ()
    except ValueError:
        return ()
    return got if 3 <= len(got) <= 4 else ()


RELEASES = ["5.0.0", "5.0.0.1", "4.2.0", "4.2.0.12", "10.20.30", "0.0.0", "9999.9999.9999.9999", "5.01.0"]


@pytest.mark.parametrize("text", RELEASES)
def test_a_release_of_the_form_reads_as_every_former_parse_read_it(text):
    assert numbers(text) == _join(text) == _channel(text) == _update(text) != ()


@pytest.mark.parametrize(("text", "want"), [
    ("v5.0.0", (5, 0, 0)), ("v5.0.0.3", (5, 0, 0, 3)),
    ("5.0", ()), ("6", ()), ("6.0.0.0.1", ()), ("", ()), ("v", ()),
    ("1_0.0.0", ()), ("+5.0.0", ()), ("5.0.0-rc1", ()), ("5..0", ()),
    ("٥.0.0", ()), ("5.0.٠", ()),
    ("9" * 5000 + ".0.0", ()),
    (None, ()), (500, ()), (5.0, ()),
])
def test_edges_off_the_form_are_empty(text, want):
    assert numbers(text) == want


def test_empty_is_below_any_release_and_a_hotfix_sits_between_releases():
    assert () < numbers("0.0.0") < numbers("5.0.0") < numbers("5.0.0.1") < numbers("5.0.1")
    assert numbers("6.0") < numbers("5.0.0"), "линия не по форме сошла за более новую"
