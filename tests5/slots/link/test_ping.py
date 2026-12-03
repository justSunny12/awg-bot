"""Пинг шлюза по линку (`ping`, память пинга в `link`): медиана трёх запросов службы хоста по интерфейсу слота;
успех помнится сутки, неудача — пять минут; служба хоста не ответила — отказ, а не «шлюз молчит».

Цена ошибки: при лежащем шлюзе каждое открытие карточки снова стоит три пинга по 2 с; удачный замер недельной
давности показывается как свежий; занятая служба хоста превращается в «шлюз не отвечает», и администратор
идёт чинить живой шлюз; пинг уходит по чужому интерфейсу и меряет другой шлюз.
"""
from __future__ import annotations

import pytest

from awgbot.agent.slots import model as m
from awgbot.core.link.model import PING_COUNT, SlotPing
from awgbot.proto.errors import ApiError
from tests5.kit import refused

from .._make import FIRST_LINK, link_name, moment, why


def _two(w):
    w.usable_slot(1)
    w.usable_slot(2)
    w.trail.clear()


def test_the_ping_asks_the_host_for_the_median_of_three_on_the_slot_link(w):
    _two(w)
    with w.admin_acts():
        got = w.slots.ping(2)
    assert got == 12
    calls = w.trail.of("link.slot_ping")
    assert [(str(a["iface"]), a["count"]) for a in calls] == [(link_name(2), PING_COUNT)], \
        "пинг ушёл не по линку слота или не тремя запросами"


def test_the_first_slot_is_pinged_on_the_base_link(w):
    _two(w)
    with w.admin_acts():
        w.slots.ping(1)
    assert [str(a["iface"]) for a in w.trail.of("link.slot_ping")] == [FIRST_LINK]


def test_a_successful_ping_is_remembered_for_a_day(w):
    _two(w)
    w.host_answer("link.slot_ping", SlotPing(ms=37))
    with w.admin_acts():
        w.slots.ping(1)
    at = moment(w.clock.now())
    assert w.slots.link(1).ping == m.Ping(ms=37, at=at)
    assert w.slots.link(1).ping_failed is False
    w.clock.shift(hours=23, minutes=59)
    assert w.slots.link(1).ping == m.Ping(ms=37, at=at), "удачный замер забыт раньше суток"
    w.clock.shift(minutes=2)
    assert w.slots.link(1).ping is None, "замер старше суток показывается как свежий"


def test_the_ping_memory_is_per_slot(w):
    _two(w)
    with w.admin_acts():
        w.slots.ping(1)
    assert w.slots.link(1).ping is not None
    assert w.slots.link(2).ping is None, "замер одного слота приписан другому"


def test_a_silent_gateway_answers_none_and_is_remembered_for_five_minutes(w):
    _two(w)
    w.host_answer("link.slot_ping", SlotPing(ms=None))
    with w.admin_acts():
        assert w.slots.ping(2) is None
    assert w.slots.link(2).ping_failed is True
    w.clock.shift(minutes=4, seconds=50)
    assert w.slots.link(2).ping_failed is True, "неудача забыта раньше пяти минут"
    w.clock.shift(seconds=20)
    assert w.slots.link(2).ping_failed is False, "неудача помнится дольше пяти минут"


def test_reading_the_link_after_a_failure_does_not_ping_again(w):
    """Пинг меряет только действие `ping`: чтение линка отдаёт память, а не три запроса по 2 с."""
    _two(w)
    w.host_answer("link.slot_ping", SlotPing(ms=None))
    with w.admin_acts():
        w.slots.ping(2)
    w.trail.clear()
    w.slots.link(2)
    w.slots.links()
    assert w.trail.of("link.slot_ping") == [], "чтение карточки снова пинговало лежащий шлюз"


def test_a_new_success_clears_the_failure(w):
    _two(w)
    w.host_answer("link.slot_ping", SlotPing(ms=None))
    with w.admin_acts():
        w.slots.ping(1)
    w.host_answer("link.slot_ping", SlotPing(ms=20))
    with w.admin_acts():
        assert w.slots.ping(1) == 20
    got = w.slots.link(1)
    assert got.ping_failed is False and got.ping is not None and got.ping.ms == 20


@pytest.mark.parametrize("code, why_", [("failed", "exit"), ("busy", "lock"), ("unavailable", "socket")])
def test_a_host_that_did_not_answer_is_refused_not_silence(w, code, why_):
    """Служба хоста отказала, занята или молчит — `unavailable`, и память пинга не становится «не отвечает»."""
    _two(w)
    w.host_refuse("link.slot_ping", code, why=why_)
    with w.admin_acts():
        e = refused(w.slots.ping, 1)
    assert e.name == "unavailable", f"отказ службы хоста пришёл как {e.name}"
    assert (e.data.get("via"), e.data.get("op")) == ("core", "link.slot_ping")
    assert w.slots.link(1).ping_failed is False, "отказ службы хоста записан как «шлюз не отвечает»"


def test_a_host_refusal_keeps_the_last_good_ping(w):
    _two(w)
    with w.admin_acts():
        w.slots.ping(1)
    before = w.slots.link(1).ping
    w.host_refuse("link.slot_ping", "busy", why="lock")
    with w.admin_acts():
        refused(w.slots.ping, 1)
    assert w.slots.link(1).ping == before, "отказ службы хоста стёр удачный замер"


def test_pinging_a_missing_slot_is_refused_without_the_host(w):
    _two(w)
    with w.admin_acts():
        with pytest.raises(ApiError) as e:
            w.slots.ping(9)
    assert why(e) == ("failed", m.NO_SLOT)
    assert w.trail.of("link.slot_ping") == [], "пинг слота, которого нет, ушёл к службе хоста"


def test_the_ping_emits_no_event(w):
    _two(w)
    w.host_answer("link.slot_ping", SlotPing(ms=None))
    with w.admin_acts():
        w.slots.ping(1)
    assert w.events("slots").kinds() == []


def _meanwhile(w, change, answer):
    """Пинг идёт, а тем временем `change(ctx)` в своей транзакции меняет строку слота 2."""
    ctx = w.built.api._ctx

    def run(**a):
        with ctx.store.tx():
            change(ctx)
        return answer
    w.host_answer("link.slot_ping", run)
    return ctx


@pytest.mark.parametrize("answer", [SlotPing(ms=33), SlotPing(ms=None)], ids=["ok", "silent"])
def test_a_ping_ending_after_the_slot_went_to_another_gateway_is_not_remembered(w, answer):
    _two(w)
    other = w.admin_device("Other")
    ctx = _meanwhile(w, lambda c: c.store.rows.device_put(2, int(other)), answer)
    with w.admin_acts():
        w.slots.ping(2)
    got = w.slots.link(2)
    assert got.ping is None and got.ping_failed is False, "итог пинга прежнего шлюза записан под номером нового"
    assert ctx.store.state.text("routing_gw_ping", 2) is None


@pytest.mark.parametrize("answer", [SlotPing(ms=33), SlotPing(ms=None)], ids=["ok", "silent"])
def test_a_ping_ending_after_the_slot_was_removed_leaves_no_trace(w, answer):
    _two(w)
    ctx = _meanwhile(w, lambda c: c.store.rows.delete(2), answer)
    with w.admin_acts():
        w.slots.ping(2)
    assert ctx.store.state.text("routing_gw_ping", 2) is None, "пинг снятого слота записан"
    assert ctx.live.ping_failed_at(2) is None, "неудача пинга снятого слота осталась в памяти"
