"""Срок на монотонных часах с признаком загрузки хоста (common/livestep.py:
`mono_boot_lost`, `mono_expired(…, boot=, mark_boot=)`).

Монотонные часы начинаются с загрузки ядра. Срок, записанный в базе при хосте,
загруженном меньше часа назад, после перезагрузки лежит в будущем ближе часа —
по одним часам его не отличить от настоящего. Признак загрузки, сохранённый рядом
с отметкой, отличает: другая загрузка — срок вышел. Отметка без признака
(записана прежним выпуском) и не прочитанный признак этой загрузки — по одним
часам, как прежде.

Цена ошибки: срок прежней загрузки, принятый за настоящий, — шаг ждёт до 35 минут
процесса, которого после перезагрузки нет; срок, вышедший без перезагрузки из-за
пустого признака, — срыв живого шага.
"""
from __future__ import annotations

import pytest

from awgbot.common import livestep
from awgbot.util import livestep as legacy

pytestmark = pytest.mark.unit

NOW = 100.0
NEAR = NOW + 600.0                     # срок через 10 минут — по одним часам ещё идёт


@pytest.mark.parametrize("mark_boot, boot, lost", [
    ("boot-a", "boot-b", True),
    ("boot-a", "boot-a", False),
    ("", "boot-b", False),             # отметка прежнего вида
    (None, "boot-b", False),
    ("boot-a", "", False),             # признак этой загрузки не прочитан
    ("", "", False),
])
def test_only_two_known_and_different_boots_make_a_mark_foreign(mark_boot, boot, lost):
    assert livestep.mono_boot_lost(mark_boot, boot) is lost


def test_a_near_deadline_from_another_boot_has_expired():
    assert livestep.mono_expired(NEAR, NOW) is False
    assert livestep.mono_expired(NEAR, NOW, boot="boot-b", mark_boot="boot-a") is True


def test_a_near_deadline_of_this_boot_still_runs_and_a_passed_one_expires():
    assert livestep.mono_expired(NEAR, NOW, boot="boot-a", mark_boot="boot-a") is False
    assert livestep.mono_expired(NOW - 1, NOW, boot="boot-a", mark_boot="boot-a") is True


@pytest.mark.parametrize("boot, mark_boot", [("boot-b", ""), ("", "boot-a"), ("", "")])
def test_without_both_boots_the_deadline_reads_by_the_clock_as_before(boot, mark_boot):
    for deadline in (NEAR, NOW - 1, NOW + livestep.MONO_SANE_S + 1, 0, None, "x"):
        assert livestep.mono_expired(deadline, NOW, boot=boot, mark_boot=mark_boot) is \
            livestep.mono_expired(deadline, NOW), deadline


def test_no_deadline_is_never_expired_even_from_another_boot():
    assert livestep.mono_expired(0, NOW, boot="boot-b", mark_boot="boot-a") is False
    assert livestep.mono_expired(None, NOW, boot="boot-b", mark_boot="boot-a") is False


def test_the_legacy_path_gives_the_same_helpers():
    assert legacy.mono_boot_lost is livestep.mono_boot_lost and legacy.mono_expired is livestep.mono_expired
