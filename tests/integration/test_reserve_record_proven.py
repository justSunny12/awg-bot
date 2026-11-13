"""Надзор за записью DNS и «↩️ Вернуть запись», когда сервер сменил адрес, а записанный
собственный ещё прежний (record/dns.py): запись на адресе, по которому этот сервер видят
второй сервер пары (`self_seen.you`) или его шлюз на связи (поле снимка `srv_ep`), — не
«указывает не сюда». Мир — основа в паре с подставной записью DNS
(tests/integration/_reserve_move.py), снимки и сессии шлюзов — подмены.

Цена ошибки: Т-РУ16 с кнопкой после того, как администратор сам перевёл запись на новый
адрес, — одно нажатие возвращает пользователей на мёртвый прежний адрес; молчание о
чужом недоказанном адресе — угон записи остаётся незамеченным; отказ кнопки, сходивший к
провайдеру DNS, — запись уже изменена, а сказано «не изменена».
"""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.record.dns import PROVEN, proven_by
from awgbot.common import settings
from awgbot.domain.services.reserve import dns as dnsmod
from awgbot.proto import events as ev
from awgbot.util import backoff
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_move import OWN_IP

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv

MOVED = "203.0.113.7"          # новый адрес этого сервера: его называют второй сервер или шлюз
FOREIGN = "203.0.113.77"       # чужой адрес: его не называет никто


@pytest.fixture()
def watch(mv, monkeypatch):
    monkeypatch.setattr(backoff.random, "uniform", lambda a, b: 1.0)
    mv.clock.advance(1000)
    mv.gws = []                                             # слоты этого сервера глазами резерва
    monkeypatch.setattr(mv.svc, "reserve_gateway_views", lambda: list(mv.gws))
    return mv


def _tick(w) -> list:
    w.clock.advance(dnsmod.RECORD_WATCH_SECONDS + 1)
    assert w.svc.reserve_record_watch_tick() == []
    return rm.told(w.svc)


def _mark(w) -> str:
    return str(w.svc.rsv_get("rsv_record_watch").get("told") or "")


def _pair_sees(w, you: str, *, told: bool) -> None:
    w.svc.rsv_update("rsv_view", self_seen={"you": you, "ok": False, "told": you if told else ""})


def _gateway(slot: int, srv_ep: str, *, online: bool = True) -> dict:
    return {"slot": slot, "name": f"GW{slot}", "online": online, "srv_ep": srv_ep, "rsv1": True, "seen": "ok"}


# ── правило ──────────────────────────────────────────────────────────────────

def test_who_proves_an_address():
    seen = {"you": MOVED, "ok": False, "told": MOVED}
    assert proven_by(MOVED, seen, []) == ("pair", None)
    assert proven_by(MOVED, None, [_gateway(2, MOVED)]) == ("gateway", {"id": 2, "name": "GW2"})
    assert proven_by(MOVED, {}, [_gateway(2, MOVED, online=False)]) is None, "шлюз не на связи — его снимок устарел"
    assert proven_by(FOREIGN, seen, [_gateway(2, MOVED)]) is None
    for mark in ("", "missing", "multi:203.0.113.7,203.0.113.8", PROVEN + MOVED):
        assert proven_by(mark, {"you": mark}, [_gateway(1, mark)]) is None, f"отметка {mark!r} принята за адрес"


# ── надзор ───────────────────────────────────────────────────────────────────

def test_a_record_on_the_address_the_pair_sees_is_not_foreign(watch):
    _pair_sees(watch, MOVED, told=True)
    watch.dns.auth = [MOVED]
    assert _tick(watch) == [], "о расхождении адреса уже сказано — ничего нового"
    assert _mark(watch) == PROVEN + MOVED
    assert _tick(watch) == [] and _mark(watch) == PROVEN + MOVED


def test_a_record_on_the_address_a_gateway_reached_is_not_foreign(watch):
    watch.gws.append(_gateway(1, MOVED))
    watch.dns.auth = [MOVED]
    (told,) = _tick(watch)
    assert (told.kind, told.variant) == (ev.evt_reservePair_own_address_differs, "gateway"), told
    assert told.fields == {"gateway": {"id": 1, "name": "GW1"}, "seen": MOVED, "own": OWN_IP}
    assert _mark(watch) == PROVEN + MOVED
    assert _tick(watch) == [], "слово о расхождении повторено"


def test_the_address_change_is_said_by_the_watch_if_nobody_said_it_yet(watch):
    """Второй сервер видел этот сервер с другого адреса «с самого начала» (об этом не говорилось), а
    теперь на него указывает запись — расхождение значимо: одно слово, вариантом пары."""
    _pair_sees(watch, MOVED, told=False)
    watch.dns.auth = [MOVED]
    (told,) = _tick(watch)
    assert (told.kind, told.variant) == (ev.evt_reservePair_own_address_differs, "pair")
    assert (told.fields["seen"], told.fields["own"]) == (MOVED, OWN_IP)
    assert _tick(watch) == []


def test_an_unproven_foreign_address_is_announced_as_before(watch):
    _pair_sees(watch, MOVED, told=True)
    watch.gws.append(_gateway(1, MOVED))
    watch.dns.auth = [FOREIGN]
    (told,) = _tick(watch)
    assert told.name == ev.name(ev.evt_reserveSwitch_dns_record_anomaly, "foreign") and told.actions == ("do:record_back",)
    assert _mark(watch) == FOREIGN


def test_a_proof_that_came_after_the_alarm_upgrades_the_mark(watch):
    watch.dns.auth = [MOVED]
    assert len(_tick(watch)) == 1 and _mark(watch) == MOVED, "условие теста: недоказанный адрес — Т-РУ16"
    _pair_sees(watch, MOVED, told=True)
    assert _tick(watch) == [] and _mark(watch) == PROVEN + MOVED


def test_fixing_the_own_address_clears_the_mark(watch):
    _pair_sees(watch, MOVED, told=True)
    watch.dns.auth = [MOVED]
    _tick(watch)
    settings.set_value("app.network.self_host", MOVED)
    assert _tick(watch) == [] and _mark(watch) == ""


# ── «↩️ Вернуть запись» ──────────────────────────────────────────────────────

def test_the_return_refuses_on_a_proven_address_and_does_not_touch_the_record(watch):
    rm.automatic(watch.svc)
    _pair_sees(watch, MOVED, told=True)
    watch.dns.auth = [MOVED]
    _tick(watch)
    why = watch.svc.reserve_record_return()
    assert why and "network.self_host" in why
    assert watch.dns.sets == [], "отказ сходил к провайдеру DNS"
    assert _mark(watch) == PROVEN + MOVED
    assert len(f"Запись не изменена: {why}") <= 200, "всплывашка длиннее предела"


def test_the_button_of_an_old_message_refuses_once_the_address_is_proven(watch):
    """Т-РУ16 пришло, пока адрес никто не доказал; к нажатию второй сервер его уже назвал."""
    rm.automatic(watch.svc)
    watch.dns.auth = [MOVED]
    assert len(_tick(watch)) == 1
    watch.gws.append(_gateway(2, MOVED))
    assert watch.svc.reserve_record_return() != "" and watch.dns.sets == []


def test_the_return_from_a_foreign_address_works_as_before(watch):
    rm.automatic(watch.svc)
    _pair_sees(watch, MOVED, told=True)
    watch.dns.auth = [FOREIGN]
    _tick(watch)
    assert watch.svc.reserve_record_return() == "" and watch.dns.sets == [OWN_IP]
