"""Правки по ревью — заметки агента о резерве (domain/gateway/reserve/store.py, vote.py):
Т-РА3 при открытии пересылки ложится в очередь событий агента и ждёт доставки, приходит и
по документу основы `away`, не дублируется по слову `state{serving}`, снимается концом
переезда; отметка отданной точки (Т-РА5) привязана к попытке, взявшей точку: снимается её
исходом и `qrel`.

Обвязка — `gw`/`host` из test_gw_reserve_agent (база, rsvlink и запись DNS подменены);
`host.run` исполняет открытие и закрытие пересылки, как runtime/guestlink.

Цена ошибки: переезд при мёртвом аплинке — Т-РА3 уходит в мёртвый Telegram и теряется —
админ шлюза не узнаёт, что пользователи у резерва; по документу `away` «объявлено» записано
без события — Т-РА3 не приходит вовсе; второе событие, пока первое в пути, — два одинаковых
уведомления со звуком; заметка, пережившая закрытие пересылки, — «пользователи переехали»,
когда они уже дома; отметка точки, пережившая свой переезд, — громкое «переезд не
состоялся» на чужой срыв спустя любое время.
"""
from __future__ import annotations

import time

import pytest

from awgbot.domain.gateway.reserve import store as store_mod
from tests.unit.test_gw_quorum_decision import Q_GEN, ag, clock
from tests.unit.test_gw_reserve_agent import _checked, gw, host
from awgbot.proto import events as ev
from tests import eventkit

pytestmark = pytest.mark.unit
__all__ = ["ag", "clock", "gw", "host"]


def _moved(gw) -> list:
    """Т-РА3 в очереди событий шлюза (доставку и повтор держит очередь)."""
    return eventkit.queued(gw, ev.evt_gateway_users_moved_to_reserve)


@pytest.fixture()
def quiet_tg(gw, monkeypatch):
    monkeypatch.setattr(gw, "reserve_tgvia_tick", lambda now=None: [])


def test_the_moved_note_waits_after_the_tick_that_opens_the_forward(gw, host, quiet_tg):
    host.link = True
    host.fact = True
    cur = gw.reserve_section()
    cur["reserve_state"], cur["reserve_move"] = "serving", 3
    store_mod._write(cur, gw._RSV_STORE)
    acts = gw.reserve_watch_tick(now=time.monotonic())
    assert [a[0] for a in acts][:1] == ["open"] and len(_moved(gw)) == 1, acts
    host.run(acts)                                            # пересылка открыта, отправка не дошла
    eventkit.ack(gw, _moved(gw)[0], "failed_network")
    gw.reserve_watch_tick(now=time.monotonic() + 65)
    assert len(_moved(gw)) == 1, "недоставленный Т-РА3 не ждёт повтора при открытой пересылке"


def test_the_document_away_brings_the_moved_note(gw, host, quiet_tg):
    host.link = True
    cur = gw.reserve_section()
    cur["reserve_move"] = 3
    store_mod._write(cur, gw._RSV_STORE)
    gw.reserve_apply(_checked(gw.conf, state="away", move=3))
    assert not gw.reserve_section().get("moved_told"), "«объявлено» записано при применении документа без события"
    acts = gw.reserve_watch_tick(now=time.monotonic())
    assert [a[0] for a in acts][:1] == ["open"], acts
    assert len(_moved(gw)) == 1, "по документу away Т-РА3 не пришёл"
    host.run(acts)
    assert gw.reserve_section().get("moved_told") == 3
    eventkit.ack_all(gw)
    gw.reserve_watch_tick(now=time.monotonic() + 5)
    assert not _moved(gw), "Т-РА3 повторён тактом при открытой пересылке"


def test_the_moved_note_is_not_repeated_while_the_first_is_in_flight(gw, host):
    host.link = True
    host.fact = True
    acts = gw.reserve_state_in("serving", 5)
    host.run(acts)                                            # событие ещё в пути (исхода нет)
    gw.reserve_state_in("serving", 5)
    gw.reserve_watch_tick(now=time.monotonic() + 1)
    assert len(_moved(gw)) == 1, "второе Т-РА3, пока первое в пути"


def test_closing_the_forward_withdraws_the_undelivered_moved_note(gw, host):
    """Переезд кончился (резерв сказал `idle` — пересылка закрывается), а Т-РА3 ещё не дошло:
    «пользователи переехали» уже неправда — событие снято тем же решением."""
    host.link = True
    host.fact = True
    host.run(gw.reserve_state_in("serving", 5))
    assert len(_moved(gw)) == 1
    acts = gw.reserve_state_in("idle", 5)
    assert ("close",) in acts, acts
    assert _moved(gw) == [], "Т-РА3 ждёт доставки после закрытия пересылки"


def test_a_forward_closed_past_the_decision_withdraws_the_moved_note(gw, host, quiet_tg):
    """Пересылку закрыли мимо решения (перезапуск обвязки, руками), и по разделу она больше не
    нужна: заметка о переезде снята первым же тактом — как прежде её выбрасывал повтор."""
    host.link = True
    host.fact = True
    host.run(gw.reserve_state_in("serving", 5))
    host.open = []
    host.fact = False                                         # запись уже не на резерве — открывать незачем
    gw.reserve_watch_tick(now=time.monotonic())
    assert _moved(gw) == [], "Т-РА3 пережило закрытие пересылки"


def test_the_next_move_is_announced_after_the_previous_one_ended(gw, host):
    """Конец переезда снимает заметку своего номера; следующий переезд объявляется заново своей
    нитью — снятие прежней его не трогает."""
    host.link = True
    host.fact = True
    host.run(gw.reserve_state_in("serving", 5))
    host.run(gw.reserve_state_in("idle", 5))
    host.run(gw.reserve_state_in("serving", 6))
    told = _moved(gw)
    assert [e.fields["move"] for e in told] == [6], [e.fields for e in told]


def test_removing_the_section_withdraws_the_undelivered_moved_note(gw, host):
    host.link = True
    host.fact = True
    host.run(gw.reserve_state_in("serving", 5))
    gw.reserve_apply(None)
    assert _moved(gw) == [], "Т-РА3 пережило снятие раздела резерва"


# ── Т-РА5: отметка отданной точки — до исхода своей попытки ──────────────────

REASON = "зона: veth не поднялся"


def _failed(ag) -> list:
    """Т-РА5 в очереди событий шлюза (доставку и повтор держит очередь)."""
    return eventkit.queued(ag.svc, ev.evt_gateway_reserve_move_failed)


def _state(ag, state: str, move: int, reason: str = "") -> list[tuple]:
    body = {"state": state, "move": move, **({"reason": reason} if reason else {})}
    return ag.svc.reserve_guest_in("state", body)


def _gave_point(ag) -> None:
    ag.uns()
    assert ag.word("qneed", q_gen=Q_GEN, since="2026-10-30T10:05:00+03:00"), "подготовка: точка не отдана"


def test_after_a_move_that_took_place_a_later_failure_is_not_mine(ag):
    _gave_point(ag)
    _state(ag, "serving", 3)                                  # попытка с моей точкой: приём
    _state(ag, "idle", 3)                                     # возврат — попытка кончилась
    assert not ag.svc.reserve_section().get("share_given_at"), "отметка точки пережила свой переезд"
    _state(ag, "idle", 3, REASON)
    assert not _failed(ag), "ложное Т-РА5 на чужой срыв после состоявшегося переезда"


def test_the_failure_of_the_attempt_with_my_point_is_told(ag):
    _gave_point(ag)
    _state(ag, "serving", 3)                                  # taking — у резерва это serving
    _state(ag, "idle", 3, REASON)
    assert len(_failed(ag)) == 1, "срыв попытки с моей точкой без Т-РА5"


def test_a_failure_of_another_package_is_not_mine(ag):
    _gave_point(ag)
    _state(ag, "serving", 3)
    _state(ag, "idle", 4, REASON)
    assert not _failed(ag), "срыв попытки другого пакета — Т-РА5 этого шлюза"
    assert not ag.svc.reserve_section().get("share_given_at")


def test_qrel_before_the_attempt_lifts_the_mark(ag):
    _gave_point(ag)
    ag.word("qrel", e=7)
    assert not ag.svc.reserve_section().get("share_given_at"), "«не забираю» не сняло отметку точки"
    _state(ag, "idle", 3, REASON)
    assert not _failed(ag)


def test_qrel_during_the_attempt_keeps_the_mark_for_its_outcome(ag):
    _gave_point(ag)
    _state(ag, "serving", 3)
    ag.word("qrel", e=7)
    _state(ag, "idle", 3, REASON)
    assert len(_failed(ag)) == 1, "qrel во время приёма погасил Т-РА5 его срыва"
