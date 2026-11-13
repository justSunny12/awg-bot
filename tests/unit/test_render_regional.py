"""Шаблоны событий РФ-доступа (`render/regional`): прежние функции текста модуля
маршрутизации по прежнему пути отдают ровно то, что шаблон тройки рисует на образце
полей каталога, — имена слотов прежней разметкой модуля слотов (ссылка на карточку,
у слота без карточки — текст), владелец устройств — ссылкой на его Telegram.

Цена ошибки: администратор при лежащем шлюзе или пользователь при выдаче доступа
получает не те слова и ссылки, что раньше, — а вычитка видела прежнее.
"""
from __future__ import annotations

import html
import types

import pytest

from awgbot.agent.routing import _texts as rt
from awgbot.proto import events as ev
from awgbot.proto import events_load
from awgbot.render import events as rev
from awgbot.render import regional
from awgbot.util import timeutil

pytestmark = pytest.mark.unit

BOT = "awg_test_bot"
VIRTUAL = 30


def _sample(kind: str, variant: str = "") -> dict:
    return events_load.catalog()[kind].sample(variant)


def _marked(kind: str, variant: str = "", fields: dict | None = None, role: str = "admin") -> str:
    tpl = rev.find(kind, variant, role)
    assert tpl is not None, f"нет шаблона {kind}.{variant}"
    return tpl.marked(fields if fields is not None else _sample(kind, variant), timeutil.TZ)


def _href(kind: str, ident: int) -> str | None:
    """Правило модуля слотов: карточка слота по имени бота; у слота без карточки ссылки нет."""
    return f"https://t.me/{BOT}?start=gw-{ident}" if kind == "slot" and ident != VIRTUAL else None


def _shown(marked: str) -> str:
    return rev.resolve_refs(marked, _href)


def _gw(ref: dict) -> types.SimpleNamespace:
    return types.SimpleNamespace(id=ref["id"], name=ref["name"])


def _routing(*, why: str = "", peer: str = "", minutes: int = 3):
    """Модуль маршрутизации с портами прежней разметки: имя слота — ссылка на карточку."""
    def link(g):
        name = html.escape(g.name, quote=False)
        return name if g.id == VIRTUAL else f'<a href="https://t.me/{BOT}?start=gw-{g.id}">{name}</a>'

    def card(g):
        return regional.CARD if g.id == VIRTUAL else f'<a href="https://t.me/{BOT}?start=gw-{g.id}">{regional.CARD}</a>'
    slots = types.SimpleNamespace(link=link, display_h=lambda g: html.escape(g.name, quote=False), card_link=card,
                                  virtual=lambda g: g.id == VIRTUAL)
    reserve = types.SimpleNamespace(no_backup_why=lambda: why, peer_name=lambda: peer)
    p = types.SimpleNamespace(slots=slots, reserve=reserve, routing=types.SimpleNamespace(PROBE_NO_PATH="path"),
                              settings=types.SimpleNamespace(get_int=lambda key, default: 60))
    return types.SimpleNamespace(p=p, store=types.SimpleNamespace(get_state=lambda key: "DUMMY"),
                                 elapsed=lambda raw: minutes * 60, _RT_SWITCHED_KEY="DUMMY")


def test_the_probe_verdict_word_is_the_one_of_the_probes():
    from awgbot.infra.routing import probes
    assert regional.PROBE_NO_PATH == probes.PROBE_NO_PATH


@pytest.mark.parametrize("why", ["", "DUMMY <why>"])
@pytest.mark.parametrize("also", [[], [{"id": 5, "name": "R & 1"}, {"id": 6, "name": "R2"}]])
def test_a_gateway_down_is_the_same_as_before(why, also):
    f = dict(_sample(ev.evt_regionalRouting_unavailable, "gateway_down"), also=also, peer="B&eta", peer_why=why)
    self = _routing(why=why, peer="B&eta")
    dead = [_gw(g) for g in also]
    assert _shown(_marked(ev.evt_regionalRouting_unavailable, "gateway_down", f)) == rt._txt_rt_gw_down(
        self, _gw(f["slot"]), dead)
    assert _shown(_marked(ev.evt_regionalRouting_unavailable, "no_path", f)) == rt._txt_rt_gw_no_path(
        self, _gw(f["slot"]), dead)
    virt = dict(f, slot={"id": VIRTUAL, "name": "шлюзы «Beta»"}, virtual=True)
    assert _shown(_marked(ev.evt_regionalRouting_unavailable, "gateway_down", virt)) == rt._txt_rt_gw_down(
        self, _gw(virt["slot"]), dead)


@pytest.mark.parametrize("why", ["", "DUMMY <why>"])
@pytest.mark.parametrize("also", [[], [{"id": 5, "name": "R & 1"}]])
def test_without_an_active_slot_the_gateway_is_left_unnamed_as_before(why, also):
    """Обвязка без строки слота: активного слота нет, событие несёт пустую ссылку (номер 0) —
    шаблон даёт ту же строку, что прежняя функция текста без активного слота."""
    none = {"id": 0, "name": ""}
    f = {"slot": none} | ({"also": also} if also else {}) | ({"peer": "B&eta", "peer_why": why} if why else {})
    self = _routing(why=why, peer="B&eta")
    dead = [_gw(g) for g in also]
    assert _shown(_marked(ev.evt_regionalRouting_unavailable, "gateway_down", f)) == rt._txt_rt_gw_down(self, None, dead)
    assert _shown(_marked(ev.evt_regionalRouting_unavailable, "no_path", f)) == rt._txt_rt_gw_no_path(self, None, dead)
    assert _shown(_marked(ev.evt_regionalRouting_restored, "gateway_up", {"slot": none})) == rt._txt_rt_gw_up(self, None)


@pytest.mark.parametrize("minutes", [1, 7])
def test_a_refused_second_switch_and_a_gateway_back_are_the_same_as_before(minutes):
    f = dict(_sample(ev.evt_regionalRouting_unavailable, "switch_refused"), minutes=minutes)
    self = _routing(minutes=minutes)
    assert _shown(_marked(ev.evt_regionalRouting_unavailable, "switch_refused", f)) == rt._txt_rt_switch_refused(
        self, _gw(f["slot"]))
    f = _sample(ev.evt_regionalRouting_restored, "gateway_up")
    assert _shown(_marked(ev.evt_regionalRouting_restored, "gateway_up")) == rt._txt_rt_gw_up(self, _gw(f["slot"]))


@pytest.mark.parametrize("reason", ["path", "ok"])
@pytest.mark.parametrize("prev", [None, {"id": 2, "name": "A<b>"}])
def test_a_switch_is_the_same_as_before(reason, prev):
    f = dict(_sample(ev.evt_regionalRouting_gateway_switched), reason=reason)
    if prev is None:
        del f["from"]
    else:
        f["from"] = prev
    old = rt._txt_rt_switched(_routing(), _gw(prev) if prev else None, _gw(f["to"]), reason)
    assert _shown(_marked(ev.evt_regionalRouting_gateway_switched, fields=f)) == old


@pytest.mark.parametrize("active", [None, {"id": 2, "name": "A&"}])
def test_standby_lines_are_the_same_as_before(active):
    self = _routing()
    for kind in (ev.evt_regionalRouting_standby_down, ev.evt_regionalRouting_standby_up):
        f = dict(_sample(kind), window=180)
        if active is None:
            del f["active"]
        else:
            f["active"] = active
        g, a = _gw(f["slot"]), _gw(active) if active else None
        old = (rt._txt_rt_standby_down(self, g, a, 3) if kind == ev.evt_regionalRouting_standby_down
               else rt._txt_rt_standby_up(self, g, a))
        assert _shown(_marked(kind, fields=f)) == old


def test_infra_and_list_sources_are_the_same_as_before():
    url, err = "https://example.org/list?a=1&b=<c>", "HTTP 404 <x>"
    f = {"reason": err}
    assert _marked(ev.evt_regionalRouting_apply_failed, fields=f) == rt._TXT_RT_INFRA_BAD.format(err=rt._e(err))
    assert _marked(ev.evt_regionalRouting_apply_restored, fields={}) == rt._TXT_RT_INFRA_OK
    for n in (None, 40):
        f = {"url": url} | ({"count": n} if n is not None else {})
        want = n if n is not None else "?"
        assert _marked(ev.evt_regionalRouting_lists_source_restored, fields=f) == rt._TXT_RT_SRC_OK.format(
            url=rt._e(url), n=want)
        assert _marked(ev.evt_regionalRouting_lists_update_failed, "empty", f) == rt._TXT_RT_SRC_STALE.format(
            url=rt._e(url), n=want)
    for variant, words in (("down", rt._TXT_RT_SRC_DOWN), ("gone", rt._TXT_RT_SRC_GONE)):
        for reason in (None, err):
            f = {"url": url, "tries": 3} | ({"reason": reason} if reason else {})
            assert _marked(ev.evt_regionalRouting_lists_update_failed, variant, f) == words.format(
                url=rt._e(url), err=rt._e(reason or "?"), tries=3)


@pytest.mark.parametrize("who", [{"tg_name": "Tg & Co", "tg_username": "owner_test"},
                                 {"tg_name": "", "tg_username": ""}])
def test_access_granted_and_revoked_are_the_same_as_before(who):
    from awgbot.render import routing
    from awgbot.util.textfmt import client_link
    client = types.SimpleNamespace(id=12, name='Проба "x"', tg_id=4242, **who)

    def person(kind: str, ident: int) -> str | None:
        assert (kind, ident) == ("profile_tg", client.id)
        return f"https://t.me/{client.tg_username}" if client.tg_username else f"tg://user?id={client.tg_id}"
    for kind, user, holder in ((ev.evt_regionalRouting_access_granted, routing.GRANTED_NOTICE, routing.granted_holder),
                               (ev.evt_regionalRouting_access_revoked, routing.REVOKED_NOTICE, routing.revoked_holder)):
        f = {"profile": {"id": client.id, "name": client.name}} | ({"owner_name": who["tg_name"]} if who["tg_name"]
                                                                   else {})
        assert _marked(kind, fields=f, role="user") == user
        assert rev.resolve_refs(_marked(kind, fields=f, role="holder"), person) == holder(client_link(client))
