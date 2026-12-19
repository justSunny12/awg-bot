"""Состояние доступа глазами субъекта (`Subject.state`): нет доступа / обвязка сломана / разрешён, а трафик не
проходит / проходит.

Цена ошибки: сломанная обвязка выглядит как «доступа нет» — администратор поломки на главной не видит, а человек
теряет раздел и переключатели, хотя доступ ему разрешён; «доступа нет» уже — видит раздел при выключенном или неразвёрнутом доступе. «Проходит» по иному
определению, чем у администратора, — человек и администратор видят разное об одном и том же тракте; трафик не
проходит, а человеку сказано «работает» — он ищет поломку у себя.
"""
from __future__ import annotations

import itertools
import json

import pytest

from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import Subject
from awgbot.proto.codec import MethodCodec
from awgbot.proto.errors import ApiError

from ._make import ON, World, slot

TICKS = 8                                        # потолок тактов до факта; факт обычно наступает раньше


def _passing(w: World) -> bool:
    with w.as_(1):
        return bool(w.rt.engine().passing)


def _tick_until(w: World, want: bool) -> None:
    """Такты живости, пока замер не скажет `want` (ждём факта, а не числа тактов)."""
    for _ in range(TICKS):
        w.tick("routing.liveness")
        w.clock.shift(seconds=31)
        if _passing(w) is want:
            return
    raise AssertionError(f"за {TICKS} тактов замер не сказал passing={want}")


def _world(make, *, link_ok: str | None, allowed: bool = True) -> tuple[World, int]:
    """Доступ развёрнут и включён, один пригодный слот; `link_ok` — каким был последний замер такта (`None` — тактов
    не было вовсе). Ответ — стенд и профиль владельца с одним устройством."""
    w = make(settings=dict(ON), slots=[slot(1)])
    w.route.alive = {1} if link_ok == "1" else set()
    w.admin(1)
    p = w.user(700)
    w.dev(p, as_=700)
    if allowed:
        w.allow(p)
    w.run_start()                     # шаг старта набирает память самопроверки: без неё чтение не ходит к хосту
    if link_ok is not None:
        w.tick("routing.liveness")
        w.clock.shift(seconds=31)
        if link_ok == "1":
            _tick_until(w, True)
        assert _passing(w) is (link_ok == "1")
    return w, p


def _break(w: World, *, enabled: bool, link: bool, selfcheck: bool) -> None:
    """Снять одно из условий после замера: выключить доступ, забыть линк обвязки, уронить самопроверку (память
    вердикта — у процесса, поэтому перезапуск)."""
    if not selfcheck:
        w.nat.reset("covers").answer("covers", False)
        w.restart()
        w.run_start()
    if not enabled:                              # после перезапуска: стенд собирает настройки заново
        with w.as_(1):
            w.rt.enabled_put(False)
    if not link:
        w.base_link = None


CASES = list(itertools.product((True, False), repeat=4))
LINK_OK = ("1", "0", None)


@pytest.mark.parametrize("link_ok", LINK_OK)
@pytest.mark.parametrize("allowed,enabled,link,selfcheck", CASES)
def test_off_is_no_access_broken_is_the_selfcheck_and_up_is_the_passing_traffic(make, allowed, enabled, link,
                                                                             selfcheck, link_ok):
    w, p = _world(make, link_ok=link_ok, allowed=allowed)
    _break(w, enabled=enabled, link=link, selfcheck=selfcheck)
    state = w.rt.subject(p).state
    if not (allowed and enabled and link):
        want = "off"
    elif not selfcheck:
        want = "broken"                        # при любом замере: старый «проходит» поломки обвязки не отменяет
    else:
        want = "up" if link_ok == "1" else "down"
    assert state == want, f"«{state}» при последнем замере {link_ok!r}"


def _failed(make, layer: str) -> tuple[World, int]:
    """Мир с непрошедшей самопроверкой: слой `layer` — `no_nat` (маскарада нет) либо `unknown` (не узнать)."""
    w, p = _world(make, link_ok="1")
    w.nat.reset("covers").answer("covers", None if layer == "unknown" else False)
    w.restart()
    w.run_start()
    with w.as_(1):
        got = w.rt.engine()
    assert (got.why, got.layer) == ("selfcheck", layer)
    return w, p


def test_a_selfcheck_that_is_not_known_is_not_a_breakage(make):
    """Не узнать — не «сломано»: «не удалось развернуть» об обвязке, которую не спросили, было бы ложью."""
    w, p = _failed(make, "unknown")
    assert w.rt.subject(p).state == "off"


@pytest.mark.parametrize("how", ["deploy", "restored"])
def test_a_layer_that_is_being_deployed_is_not_broken_yet(make, how):
    """Идёт развёртывание (своё или после восстановления из копии): администратор видит «разворачивается», а не
    поломку; кончилось — снова поломка."""
    w, p = _failed(make, "no_nat")
    assert w.rt.subject(p).state == "broken"
    if how == "deploy":
        with w.as_(1):
            w.rt.provision()
    else:
        w.provisioning.reset("pending").answer("pending", True)
    with w.as_(1):
        assert w.rt.engine().why == "provisioning"
    assert w.rt.subject(p).state == "off"


def test_the_liveness_tick_moves_the_state_and_switching_off_hides_it(make):
    w, p = _world(make, link_ok="1")
    assert w.rt.subject(p).state == "up"
    w.route.alive = set()
    _tick_until(w, False)
    assert w.rt.subject(p).state == "down", "слот замолчал, а субъекту трафик по-прежнему «проходит»"
    w.route.alive = {1}
    _tick_until(w, True)
    assert w.rt.subject(p).state == "up"
    with w.as_(1):
        w.rt.enabled_put(False)
    assert w.rt.subject(p).state == "off", "выключенный администратором доступ виден субъекту"


@pytest.mark.parametrize("link_ok,want", [("1", "up"), ("0", "down"), (None, "down")])
def test_the_holder_sees_the_state_by_the_owners_grant(make, link_ok, want):
    w, p = _world(make, link_ok=link_ok)
    friend = w.user(800, "Bob")
    lent = w.dev(p, "Lent", as_=700)
    w.hand(lent, 700, 800)
    assert w.rt.subject(friend).state == want, "держатель видит не то, что владелец"
    assert w.rt.subject(friend).state == w.rt.subject(p).state


def test_the_holder_of_a_device_whose_owner_is_not_allowed_has_no_access(make):
    w, p = _world(make, link_ok="1", allowed=False)
    friend = w.user(800, "Bob")
    lent = w.dev(p, "Lent", as_=700)
    w.hand(lent, 700, 800)
    assert w.rt.subject(friend).state == "off"
    assert w.rt.subject(p).state == "off"


@pytest.mark.parametrize("link_ok,want", [("1", "up"), ("0", "down"), (None, "down")])
def test_the_admin_profile_is_allowed_without_a_grant(make, link_ok, want):
    w, _p = _world(make, link_ok=link_ok, allowed=False)
    admin = w.users.admin_ensure().id
    w.dev(admin, "Laptop", as_=1)
    assert w.rt.subject(admin).state == want


@pytest.mark.parametrize("link_ok", LINK_OK)
@pytest.mark.parametrize("enabled", (True, False))
def test_every_subject_in_the_list_has_the_state_of_its_own_read(make, link_ok, enabled):
    w, p = _world(make, link_ok=link_ok)
    q = w.user(800, "Bob")
    w.dev(q, as_=800)
    w.allow(q)
    _break(w, enabled=enabled, link=True, selfcheck=True)
    with w.as_(1):
        subs = w.rt.subjects()
    assert {s.profile for s in subs} >= {p, q}
    for s in subs:
        assert s.state == w.rt.subject(s.profile).state, f"перечень и чтение профиля {s.profile} расходятся"


def test_the_holder_sees_the_breakage_by_the_owners_grant(make):
    w, p = _failed(make, "no_nat")
    friend = w.user(800, "Bob")
    lent = w.dev(p, "Lent", as_=700)
    w.hand(lent, 700, 800)
    with w.as_(1):
        states = {s.profile: s.state for s in w.rt.subjects()}
    assert w.rt.subject(friend).state == states[friend] == states[p] == "broken"


@pytest.mark.parametrize("link_ok", LINK_OK)
def test_the_subject_and_the_admin_agree_on_passing(make, link_ok):
    w, p = _world(make, link_ok=link_ok)
    state = w.rt.subject(p).state
    with w.as_(1):
        eng = w.rt.engine()
    assert eng.working is True, "обвязка стенда не цела — сравнивать не с чем"
    assert state != "off"
    assert eng.passing is (state == "up"), f"субъекту «{state}», администратору passing={eng.passing}"


def _codec() -> MethodCodec:
    return MethodCodec(routing_api.Api.subject, owner=routing_api.__name__)


@pytest.mark.parametrize("link_ok", LINK_OK)
def test_the_state_survives_the_wire_and_the_former_flag_is_gone(make, link_ok):
    w, p = _world(make, link_ok=link_ok)
    with w.as_(700):
        value = w.rt.subject(p)
    wire = json.loads(json.dumps(_codec().encode_result(value)))
    assert "visible" not in wire and wire["state"] == value.state
    back = _codec().decode_result(wire)
    assert back == value and type(back) is Subject


def test_the_wire_refuses_a_state_outside_the_list(make):
    w, p = _world(make, link_ok="1")
    wire = json.loads(json.dumps(_codec().encode_result(w.rt.subject(p))))
    wire["state"] = "maybe"
    with pytest.raises(ApiError) as e:
        _codec().decode_result(wire)
    assert e.value.name == "invalid"
