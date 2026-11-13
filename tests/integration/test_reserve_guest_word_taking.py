"""Слово гостя о его журнале (`_rsv_guest_jrn`, память резерва) — одного приёма: начало приёма
(вход в `taking` по ключу основы — move/inbound_go и по точкам или коду — opening/opening) снимает
слово прошлого гостя сразу, а не при первом чтении в `taking`.

Без этого приём, прошедший `taking` → `serving` без единого чтения памяти, читал в `serving` числа
прошлого гостя: проверка момента слова действует только при `taking`.

Цена ошибки: эпоха, точка и последний номер прошлого гостя уходят основе в `st` и в выбор эпохи
досылки — основа сверяет точку следования не с тем гостем.
"""
from __future__ import annotations

import pytest

from awgbot.util import timeutil

from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration.test_reserve_hosting import host
from tests.integration.test_reserve_record_unknown import POINTS

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["host"]


def _guest(svc) -> tuple[int, int, int]:
    return svc._keep_guest_int("e"), svc._keep_guest_int("fork"), svc._keep_guest_int("last")


def _previous_guest_said(svc) -> None:
    """Прошлый приём: гость сказал о журнале; приём кончился без чтения памяти (связи с основой не
    было), момент слова — до начала следующего."""
    svc.reserve_set_in("serving")
    svc.reserve_guest_jrn_seen({"e": 5, "fork": 9, "last": 12})
    svc.__dict__["_rsv_guest_jrn"]["at"] = timeutil.to_iso(timeutil.shift(timeutil.now(), -600))
    svc.reserve_set_in("idle", fail_at="")


def _by_key(h, monkeypatch) -> None:
    assert h.svc.reserve_go_req_in(7, "button") == "", "подготовка: приём по ключу основы не начат"


def _by_points(h, monkeypatch) -> None:
    svc = h.svc
    monkeypatch.setattr(svc, "_code_block", lambda: "")
    monkeypatch.setattr(svc, "reserve_zone_shell_ensure", lambda: None)
    monkeypatch.setattr(svc, "reserve_auto_block", lambda: "")
    svc.reserve_open_by_points(dict(POINTS), "dead", "q")


@pytest.mark.parametrize("start", [_by_key, _by_points], ids=["key", "points"])
def test_the_previous_guests_word_is_gone_once_the_hosting_begins(host, monkeypatch, start):
    svc = host.svc
    _previous_guest_said(svc)
    start(host, monkeypatch)
    assert svc.reserve_in() == "taking", "подготовка: приём не начат"
    svc.reserve_set_in("serving")                        # taking → serving без единого чтения памяти
    assert _guest(svc) == (0, 0, 0), "в новом приёме — числа прошлого гостя"


@pytest.mark.parametrize("start", [_by_key, _by_points], ids=["key", "points"])
def test_the_new_guests_word_lives_through_the_hosting(host, monkeypatch, start):
    """Контроль: слово нового гостя, сказанное после начала приёма, действует и в `serving`."""
    svc = host.svc
    _previous_guest_said(svc)
    start(host, monkeypatch)
    svc.reserve_guest_jrn_seen({"e": 7, "fork": 20, "last": 21})
    assert _guest(svc) == (7, 20, 21)
    svc.reserve_set_in("serving")
    assert _guest(svc) == (7, 20, 21), "слово этого гостя пропало при переходе приёма"
