"""Пересылка с линка к резерву: решает такт — по слову (резерва `serving`, основы `away`) вместе с фактом записи
DNS; «не знаю» факта её не меняет. События о переезде: по своему взгляду в момент открытия, раз на номер; срыв
приёма — кодом из слова резерва.

Цена ошибки: пересылка, открытая по одному слову без записи, уводит пользователей живого сервера на резерв;
закрытая по «не узнать» — рвёт им связь посреди переезда; уведомление на каждом такте — администратор глохнет к
нужному; громкое «сервер не виден» при видимом сервере — ложная тревога письмом.
"""
from __future__ import annotations

import pytest

from awgbot.agent.wire.pair.guest import GwState

from . import _make as M
from ._vote import see, unseen

OPEN = "evt_gateway_users_moved_to_reserve"
FAIL = "evt_gateway_reserve_move_failed"


def _session(rig, state: str = "serving", move: int = 7, **kw):
    rig.put(**kw)
    rsv = rig.guest()
    rsv.say(GwState(state=state, move=move, reason="dead" if state == "serving" else None, e=M.E))  # type: ignore[arg-type]
    rsv.sync()
    return rsv


def _opens(rig) -> list[str]:
    return [a["step"] for a in rig.host.calls_of("link.gw_rsv_put")]


def test_forwarding_is_closed_by_default(rig):
    rig.put()
    rig.tick()
    assert rig.api.link().open is False and "open" not in _opens(rig)


def test_serving_without_the_record_fact_keeps_forwarding_closed(rig):
    _session(rig)
    rig.net.record_answer = (M.PRIMARY_IP,)
    rig.tick()
    assert rig.api.link().open is False and "open" not in _opens(rig)


def test_serving_with_the_record_fact_opens_forwarding_for_the_zone_side(rig):
    _session(rig)
    rig.net.record_answer = (M.RSV_IP,)
    rig.tick()
    link = rig.api.link()
    assert link.open is True and link.open_since is not None
    opened = [a for a in rig.host.calls_of("link.gw_rsv_put") if a["step"] == "open"]
    assert len(opened) == 1
    assert set(M.ZONE_NETS) & set(opened[0]["sources"]), "пересылка — для сетей стороны зоны из конфига линка"
    assert M.RECORD in rig.net.records, "факт записи спрошен по имени записи раздела"


def test_the_primarys_away_opens_without_the_reserve(rig):
    rig.put(M.section(state="away", move=5))
    rig.tick()
    assert rig.api.link().open is True


def test_idle_from_the_reserve_closes(rig):
    rsv = _session(rig)
    rig.net.record_answer = (M.RSV_IP,)
    rig.tick()
    rsv.say(GwState(state="idle", move=7, e=M.E))
    rsv.sync()
    rig.tick(5)
    assert rig.api.link().open is False and _opens(rig)[-1] == "close"


@pytest.mark.parametrize("was_open", [False, True])
def test_an_unreadable_record_fact_changes_nothing(rig, was_open):
    """Не узнать ≠ нет: отказ чтения записи не открывает и не закрывает."""
    _session(rig)
    if was_open:
        rig.net.record_answer = (M.RSV_IP,)
        rig.tick()
    calls = len(rig.host.calls_of("link.gw_rsv_put"))
    rig.net.record_answer = None
    for _ in range(3):
        rig.tick(70)
    assert rig.api.link().open is was_open
    assert len(rig.host.calls_of("link.gw_rsv_put")) == calls, "по «не узнать» пересылка тронута"


def test_opening_while_the_own_server_is_seen_is_the_quiet_variant(rig):
    rig.qput()
    rig.probes()
    see(rig)
    _session(rig)
    rig.net.record_answer = (M.RSV_IP,)
    rig.tick()
    told = rig.events.of(OPEN)
    assert [e.variant for e in told] == ["seen"]
    assert told[0].fields["move"] == 7 and told[0].fields["record"] == M.RECORD


def test_opening_while_the_own_server_is_not_seen_is_the_critical_variant(rig):
    rig.qput()
    rig.probes()
    unseen(rig)
    _session(rig)
    rig.net.record_answer = (M.RSV_IP,)
    rig.tick()
    assert [e.variant for e in rig.events.of(OPEN)] == ["dead"], "сервер не виден — критичный вариант (письмо)"


def test_the_move_is_told_once_per_move_number(rig):
    rsv = _session(rig)
    rig.net.record_answer = (M.RSV_IP,)
    for _ in range(4):
        rig.tick(5)
    assert len(rig.events.of(OPEN)) == 1
    rsv.say(GwState(state="idle", move=7, e=M.E))
    rsv.sync()
    rig.tick(5)
    rsv.say(GwState(state="serving", move=7, reason="dead", e=M.E))
    rsv.sync()
    rig.tick(5)
    assert len(rig.events.of(OPEN)) == 1, "то же открытие того же номера — снова сказано"
    rsv.say(GwState(state="serving", move=8, reason="dead", e=M.E))
    rsv.sync()
    rig.tick(5)
    assert [e.fields["move"] for e in rig.events.of(OPEN)] == [7, 8], "новый номер переезда — новое уведомление"


def test_the_move_notice_is_not_repeated_after_a_restart(rig):
    _session(rig)
    rig.net.record_answer = (M.RSV_IP,)
    rig.tick()
    assert len(rig.events.of(OPEN)) == 1
    rig.restart()
    rsv = rig.guest()
    rsv.say(GwState(state="serving", move=7, reason="dead", e=M.E))
    rsv.sync()
    rig.tick(5)
    assert rig.events.of(OPEN) == [], "после перезапуска о том же переезде сказано снова"
    assert rig.api.link().open is True


def test_a_failed_move_is_told_with_the_code_of_the_reserve(rig):
    rsv = _session(rig, state="idle", move=0)
    rsv.say(GwState(state="idle", move=4, e=M.E, why="blocked"))
    rsv.sync()
    rig.tick(5)
    fails = rig.events.of(FAIL)
    assert len(fails) == 1 and fails[0].fields["reason"] == "blocked"
    assert rig.events.of(OPEN) == []


def test_a_state_without_a_failure_code_tells_no_failure(rig):
    _session(rig, state="idle", move=3)
    rig.tick(5)
    assert rig.events.of(FAIL) == []
