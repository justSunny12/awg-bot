"""Возможности журнала данных в паре (domain/services/reserve/compat.py):
`caps()` — постоянные возможности (с форматом пакета `pkg4`) и, если процесс
умеет журнал, `jrn1`; `journal_pair` — направление идёт журналом, когда `jrn1` у
обеих сторон; формат пакета один, есть журнал или нет.

Цена ошибки: `jrn1`, объявленный без JSON-функций SQLite (или когда захват
событий не встал), — основа перестаёт слать пакет на каждое изменение, а
событий нет: резерв в аварию поднимает пользователей из старого снимка;
журнал «у обеих» при одной стороне 4.0.x — резерв не понимает `jev`, основа
ждёт подтверждений вечно и не передаёт бота; общий формат со стороной прежнего
выпуска — её пакет здесь не прочитать.
"""
from __future__ import annotations

import pytest

from awgbot.common import pairid1
from awgbot.domain.services.reserve import compat
from awgbot.util import rsvjrn
from awgbot.util.rsvjrn import triggers

pytestmark = pytest.mark.unit


def test_a_process_with_json_and_capture_announces_the_journal(monkeypatch):
    monkeypatch.setattr(triggers, "_CAPTURE_FAILED", {})
    caps = compat.caps()
    assert caps[:len(compat.CAPS)] == list(compat.CAPS), "постоянные возможности пропали"
    assert "jrn1" in caps and pairid1.PKG in caps and "pkg3" not in caps, caps


def test_without_json_functions_neither_jrn1_nor_pkg3_is_announced(monkeypatch):
    """SQLite без JSON — журнал не пишется: направление идёт прежним путём."""
    monkeypatch.setattr(triggers, "_CAPTURE_FAILED", {})
    monkeypatch.setattr(rsvjrn, "json_ok", lambda conn: False)
    caps = compat.caps()
    assert "jrn1" not in caps and "pkg3" not in caps, caps
    assert caps == list(compat.CAPS)


def test_a_failed_capture_withdraws_the_journal(monkeypatch):
    """Захват не встал (SQLite отверг триггер) — JSON есть, но журнал не объявляется."""
    monkeypatch.setattr(triggers, "_CAPTURE_FAILED", {"sql": "near \"json_object\": syntax error"})
    assert "jrn1" not in compat.caps()


def test_my_side_carries_the_same_caps(monkeypatch):
    """Матрица готовности (и `st`) видят ровно то, что процесс умеет."""
    monkeypatch.setattr(triggers, "_CAPTURE_FAILED", {})
    assert "jrn1" in compat.my_side(True, True, [51820])["caps"]
    monkeypatch.setattr(rsvjrn, "json_ok", lambda conn: False)
    assert "jrn1" not in compat.my_side(True, True, [51820])["caps"]


@pytest.mark.parametrize("mine,theirs,want", [
    (["pair1", "jrn1", "id1"], ["pair1", "jrn1", "id1"], True),
    (["pair1", "jrn1"], ["pair1"], False),
    (["pair1"], ["pair1", "jrn1"], False),
    ([], [], False),
    (None, ["jrn1"], False),
])
def test_the_journal_goes_only_when_both_sides_have_jrn1(mine, theirs, want):
    assert compat.journal_pair(mine, theirs) is want


def test_one_package_format_with_or_without_the_journal_and_none_with_the_prior_release():
    """С журналом и без — один формат `pkg4`; со стороной прежнего выпуска общего формата нет."""
    new = list(compat.CAPS) + list(compat.JOURNAL_CAPS)
    assert compat.pkg_format(new, list(compat.CAPS)) == pairid1.PKG
    assert compat.pkg_format(list(compat.CAPS), new) == pairid1.PKG
    assert compat.pkg_format(new, new) == pairid1.PKG
    prior = list(pairid1.CAPS_PRIOR) + list(pairid1.JOURNAL_CAPS_PRIOR)
    assert compat.pkg_format(new, prior) == "" and compat.pkg_format(prior, new) == ""
