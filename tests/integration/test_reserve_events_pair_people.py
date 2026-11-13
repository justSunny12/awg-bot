"""Пара и люди возврата — событиями очереди: чего не видно в тестах самих шагов.

«Сервер вернулся» — участникам (владелец устройства — пользователь, только держатель —
держатель), без срока пересылки — без поля срока. Совместимость направлений: два «выключено»
одного `st` с разными причинами — два события (нить у каждого направления своя), «снова
совместим» — одно. Отказ в приёме через час — второе событие, даже пока первое ждёт доставки:
очередь его не гасит. «Базы — копии одной» сказано только вместе с отметкой в записи пары.

Цена ошибки: держатель не узнаёт, что VPN надо переподключить; администратор не видит, что
выключилось второе направление; второй отказ теряется, пока бот молчит; отметка не записалась,
а сообщение ушло — следующий `st` скажет то же ещё раз.
"""
from __future__ import annotations

import pytest

from awgbot.domain.services.reserve import compat
from awgbot.proto import events as ev
from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration import test_reserve_notify as tn
from tests.integration.test_reserve_notify import _fresh_now, world
from tests.integration.test_reserve_session import _st, paired

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["_fresh_now", "world", "paired"]


def _pid(svc, client_id: int) -> int:
    return int(svc.agent.users.get(client_id).participant)


def _returned(svc) -> list:
    assert svc.reserve_return_notify_tick() == []
    return [e for e in rm.told(svc) if e.kind == ev.evt_reserveSwitch_user_returned]


# ── «сервер вернулся» ───────────────────────────────────────────────────────

def test_the_return_notice_goes_to_the_holder_as_the_holder_and_to_the_owner_as_the_user(world, make_active_client):
    svc = world.svc
    dev, pub = world.device("Владелец", 7001, hs=tn.NOW - 10)
    owner = svc.db.get_device(dev).client_id
    holder = make_active_client(name="Держатель", tg_id=7002)
    svc.db.update_device_fields(dev, holder_client_id=holder.id)
    world.dump = [tn._peer(pub, tn.PEER_IP, tn.NOW - 60)]
    tn._home_after_return(world, minutes_ago=11)
    told = _returned(svc)
    assert sorted((e.role, e.pid) for e in told) == sorted([("user", _pid(svc, owner)), ("holder", _pid(svc, holder.id))])


def test_the_return_notice_without_a_forwarding_date_has_no_date_field(world):
    svc = world.svc
    _dev, pub = world.device("Через резерв", 7001, hs=tn.NOW - 10)
    world.dump = [tn._peer(pub, tn.PEER_IP, tn.NOW - 60)]
    tn._home_after_return(world, minutes_ago=11)
    (told,) = _returned(svc)
    assert set(told.fields) == {"returned_at"} and told.urgency == "normal", told.fields


# ── совместимость направлений ───────────────────────────────────────────────

def test_two_directions_off_for_different_reasons_are_two_events_and_back_is_one(services, paired, monkeypatch):
    services.reserve_st_in(_st())
    eventkit.take(services)
    real = compat.direction_ready

    def off(src, dst, **kw):
        out = dst.get("name") == "Beta"                   # мои пользователи к ней — «туда»
        return (False, "DUMMY версия туда") if out else (False, "DUMMY версия обратно")
    monkeypatch.setattr(compat, "direction_ready", off)
    services.reserve_st_in(_st())
    told = [(e.kind, e.fields) for e in eventkit.queued(services) if e.kind == ev.evt_reservePair_direction_off]
    assert told == [(ev.evt_reservePair_direction_off, {"peer": "Beta", "reason": "DUMMY версия туда", "direction": "out"}),
                    (ev.evt_reservePair_direction_off, {"peer": "Beta", "reason": "DUMMY версия обратно",
                                                        "direction": "in"})], eventkit.said(services)
    eventkit.take(services)
    monkeypatch.setattr(compat, "direction_ready", real)
    services.reserve_st_in(_st())
    back = [(e.kind, e.fields) for e in eventkit.take(services) if e.kind.startswith("evt_reservePair_direction")]
    assert back == [(ev.evt_reservePair_direction_on, {"peer": "Beta", "direction": "out"})], back


def test_one_reason_for_both_directions_is_one_event(services, paired, monkeypatch):
    services.reserve_st_in(_st())
    eventkit.take(services)
    monkeypatch.setattr(compat, "direction_ready", lambda src, dst, **kw: (False, "DUMMY версия обе"))
    services.reserve_st_in(_st())
    told = [e.fields for e in eventkit.take(services) if e.kind == ev.evt_reservePair_direction_off]
    assert told == [{"peer": "Beta", "reason": "DUMMY версия обе", "direction": "out"}], told


# ── отказ в приёме ──────────────────────────────────────────────────────────

def test_a_refusal_an_hour_later_is_a_second_event_while_the_first_still_waits(mv):
    svc = mv.svc
    eventkit.take(svc)
    svc.reserve_refused_here("DUMMY зона занята")
    mv.clock.advance(3601)
    svc.reserve_refused_here("DUMMY зона занята")
    told = eventkit.queued(svc, ev.evt_reserveSwitch_hosting_refused)
    assert len(told) == 2 and all(e.urgency == "silent" for e in told), eventkit.said(svc)


# ── пара на одной линии базы ────────────────────────────────────────────────

def test_the_same_base_is_told_only_together_with_its_mark(services, paired, monkeypatch):
    real, broken = services.rsv_update, [True]

    def flaky(key, **fields):
        if key == "rsv_peer_state" and fields.get("same_base_told") and broken:
            broken.clear()
            raise RuntimeError("DUMMY: запись не прошла")
        return real(key, **fields)
    monkeypatch.setattr(services, "rsv_update", flaky)
    body = _st(jrn={"mine": {"line": services.db.jrn_line()}})
    with pytest.raises(RuntimeError):
        services.reserve_st_in(body)
    assert not eventkit.queued(services, ev.evt_reservePair_same_base), "отметка не записана, а сказано"
    services.reserve_st_in(body)
    assert len(eventkit.queued(services, ev.evt_reservePair_same_base)) == 1


def test_the_all_clear_takes_both_undelivered_alarms_away(services, paired, monkeypatch):
    """Канал молчал: оба «выключено» (причины разные — нити разные) ждут в очереди. Отбой один —
    и после него ни одно «выключено» не ждёт: иначе оно пришло бы человеку после отбоя."""
    services.reserve_st_in(_st())
    eventkit.take(services)
    real = compat.direction_ready

    def off(src, dst, **kw):
        out = dst.get("name") == "Beta"
        return (False, "DUMMY версия туда") if out else (False, "DUMMY версия обратно")
    monkeypatch.setattr(compat, "direction_ready", off)
    services.reserve_st_in(_st())
    assert len([e for e in eventkit.queued(services) if e.kind == ev.evt_reservePair_direction_off]) == 2
    monkeypatch.setattr(compat, "direction_ready", real)
    services.reserve_st_in(_st())
    left = [e.kind for e in eventkit.queued(services) if e.kind.startswith("evt_reservePair_direction")]
    assert left == [ev.evt_reservePair_direction_on], left
