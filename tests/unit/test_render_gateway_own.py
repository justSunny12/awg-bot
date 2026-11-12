"""Шаблоны событий шлюза о себе (`render/gateway/own`): тревоги монитора и их отбой,
списки локальной сети, политика Telegram, бот на новом токене, смена ключей линка на
стороне шлюза, обновление агента по команде сервера, переезд на резерв и Telegram через
второй сервер, нагрузка шлюза (`render/health`).

Что стережём: место выпуска и прежняя функция текста по прежнему пути на значениях
образца каталога дают ровно то, что шаблон тройки на тех же полях (чат бота сервера —
меткой, адрес — по прежнему правилу ссылок на чат бота).
Цена ошибки: после переключения мест выпуска на события администратор шлюза получает
другие слова, чем сегодня, — а вычитка видела прежние.
"""
from __future__ import annotations

import socket
from types import SimpleNamespace

import pytest

from awgbot.agent.gw.channel import rekey as chan_rekey
from awgbot.agent.gw.cfg import _rksearch
from awgbot.agent.gw.lan import _feeds
from awgbot.agent.gw.mon import _alerts
from awgbot.bot.texts.gateway import ask
from awgbot.domain.notices import fleet as nf
from awgbot.domain.notices import reserve_gw
from awgbot.proto import events as ev
from awgbot.proto import events_load
from awgbot.render import events as rev
from awgbot.render import words
from awgbot.render.gateway import own
from awgbot.util import timeutil

pytestmark = pytest.mark.unit

HOST = 'pi<4> & "x"'
SERVER_BOT = {"username": "srv_test_bot"}


def _sample(kind: str, variant: str = "") -> dict:
    return events_load.catalog()[kind].sample(variant)


def _marked(kind: str, variant: str = "", fields: dict | None = None) -> str:
    tpl = rev.find(kind, variant, "admin")
    assert tpl is not None, f"нет шаблона {kind}.{variant}"
    return tpl.marked(_sample(kind, variant) if fields is None else fields, timeutil.TZ)


# ── монитор: тревоги серий ───────────────────────────────────────────────────

class _Check(SimpleNamespace):
    pass


def _tick(monkeypatch, *, rf: bool, checks: list, lan: dict | None, load: dict | None = None) -> dict:
    """Тексты тревоги и отбоя каждой серии, которые место выпуска отдаёт стрику."""
    said: dict = {}
    settings = SimpleNamespace(get_int=lambda key, default=0: default, get_bool=lambda key, default=False: default)
    hooks = SimpleNamespace(link_ok=lambda st: False, _rf_note=lambda tail: tail if rf else "",
                            _streak_alert=lambda key, bad, streak, on, off, **kw: said.update({key: (on, off)}) or [])
    m = SimpleNamespace(p=SimpleNamespace(hooks=hooks, settings=settings, mem={}))
    load = load or {}
    st = SimpleNamespace(checks=checks, egress_ok=False, lan=lan, kernels_missing=[], throttled=None, temp=None,
                         cpu=load.get("cpu"), ram=load.get("ram"), disk=load.get("disk"))
    monkeypatch.setattr(socket, "gethostname", lambda: HOST)
    _alerts.tick_alerts(m, st, 5)
    return said


@pytest.mark.parametrize("rf", [True, False])
def test_link_and_uplink_alerts_are_the_words_of_the_monitor(monkeypatch, rf):
    said = _tick(monkeypatch, rf=rf, checks=[], lan=None)
    fields = {"rf_down": True} if rf else {}
    assert said["link"] == (_marked(ev.evt_gateway_link_down, fields=fields), _marked(ev.evt_gateway_link_up))
    assert said["egress"] == (_marked(ev.evt_gateway_uplink_down, fields=fields),
                              _marked(ev.evt_gateway_uplink_up, fields={"host": HOST}))


@pytest.mark.parametrize("subnet", ["", "192.0.2.0/24", "<x>"])
def test_plumbing_and_transit_alerts_are_the_words_of_the_monitor(monkeypatch, subnet):
    broken = [_Check(name=f"c{i}<", ok=False, detail=f"d{i} & e", group="", off=False) for i in range(4)]
    lan_broken = [_Check(name="dns", ok=False, detail="<down>", group="lan", off=False)]
    said = _tick(monkeypatch, rf=False, checks=broken + lan_broken, lan={"subnet": subnet})
    shown = [f"{c.name} — {c.detail}" for c in broken + lan_broken][:3]
    assert said["plumbing"] == (_marked(ev.evt_gateway_plumbing_broken, fields={"checks": shown}),
                                _marked(ev.evt_gateway_plumbing_restored))
    restored = {"host": HOST} | ({"subnet": subnet} if subnet else {})
    assert said["lan"] == (_marked(ev.evt_gateway_transit_broken, fields={"checks": ["dns — <down>"]}),
                           _marked(ev.evt_gateway_transit_restored, fields=restored))


@pytest.mark.parametrize("resource", ["cpu", "ram", "disk"])
def test_gateway_load_is_its_own_event_with_the_gateway_words(monkeypatch, resource):
    said = _tick(monkeypatch, rf=False, checks=[], lan=None, load={resource: 92.0})
    assert said[resource] == (_marked(ev.evt_health_gateway_load_high, resource, {"value": 92}),
                              _marked(ev.evt_health_gateway_load_recovered, resource, {}))
    high = events_load.catalog()[ev.evt_health_gateway_load_high].resolved(resource)
    back = events_load.catalog()[ev.evt_health_gateway_load_recovered].resolved(resource)
    assert (high.after_ack, back.after_ack) == ("gw.streak_armed", "gw.streak_disarmed")
    assert high.thread is not None and back.thread is not None and back.clears
    assert high.thread.key({}, resource) == back.thread.key({}, resource) == f"health_gateway_load:{resource}"


def test_tg_route_and_lists_are_the_words_of_their_places(monkeypatch):
    f = _sample(ev.evt_gateway_tg_route_healed)
    assert _marked(ev.evt_gateway_tg_route_healed) == own.tg_route_healed(f["rules"])
    for tail in ("", "a <b> & c"):
        db = SimpleNamespace(get_state=lambda key: "2")
        n = SimpleNamespace(p=SimpleNamespace(
            guard=SimpleNamespace(lan_mode=lambda: True), db=db, conf=lambda: SimpleNamespace(admin_id=1),
            hooks=SimpleNamespace(lan_feeds_from_channel_fresh=lambda: False, lan_lists_now=lambda: (False, tail))))
        (note,) = _feeds.lan_lists_update(n)
        assert note.kind == ev.evt_gateway_transit_lists_failed
        assert note.text == _marked(ev.evt_gateway_transit_lists_failed, fields={"reason": tail})


# ── бот шлюза и ключи линка ──────────────────────────────────────────────────

def test_token_switched_and_link_keys_are_the_words_of_their_places():
    assert ask.GW_TOKEN_SWITCHED == _marked(ev.evt_gateway_bot_token_switched)
    assert chan_rekey.REPLACED == _marked(ev.evt_gateway_link_keys_superseded)
    assert chan_rekey.WITHDRAWN == _marked(ev.evt_gateway_link_keys_withdrawn, "cancelled")
    assert chan_rekey.GO_FAILED == _marked(ev.evt_gateway_link_keys_failed)
    assert own.KEYS_SWITCHED == _marked(ev.evt_gateway_link_keys_switched)


def test_the_rekey_tick_says_the_words_of_the_events():
    saved: list = []
    c = SimpleNamespace(p=SimpleNamespace(svc=SimpleNamespace(rk_save=saved.append,
                                                              rk_apply_file=lambda name: True)))
    asked = {"state": "asked", "at": 1.0, "msg": [1, 2]}
    assert _rksearch._tick(c, asked, 1.0 + _rksearch.SEARCH_SECONDS + 1)["note"] == _marked(
        ev.evt_gateway_link_keys_withdrawn, "expired")
    switched = {"state": "switched", "switched_at": 1.0, "msg": [1, 2]}
    assert _rksearch._tick(c, switched, 1.0 + _rksearch.SWITCH_SECONDS + 1)["note"] == _marked(
        ev.evt_gateway_link_keys_failed)


# ── обновление агента ────────────────────────────────────────────────────────

# вариант события → почему пришла команда и сколько было неудач (как их видит прежняя функция)
UPDATE_CASES = (("fleet", "fleet", 0), ("fleet", "", 0), ("retry", "catchup", 0), ("retry", "follow", 2),
                ("final", "catchup", len(own.RETRY_WORDS)), ("final", "follow", 7))


@pytest.mark.parametrize("variant, why, tries", UPDATE_CASES)
@pytest.mark.parametrize("state", ["rolled_back", "refused", "failed"])
@pytest.mark.parametrize("bot", [None, SERVER_BOT])
def test_update_failed_is_the_same_as_before(variant, why, tries, state, bot):
    f = {"version": "5.0.0", "prev": "4.2.0", "reason": "a <b> & c", "state": state, "tries": tries}
    got = words.linked(_marked(ev.evt_gateway_update_failed, variant, f), chats={"server_bot": bot})
    assert got == nf.agent_update_failed("5.0.0", "4.2.0", "a <b> & c", bot, state=state, why=why, tries=tries)


def test_updated_and_reverted_are_the_same_as_before():
    f = _sample(ev.evt_gateway_updated)
    assert _marked(ev.evt_gateway_updated) == nf.agent_updated(f["version"])
    f = _sample(ev.evt_gateway_reverted)
    assert _marked(ev.evt_gateway_reverted) == nf.agent_reverted(f["prev"], f["version"])


def test_the_server_chat_is_a_mark_without_a_bot_address():
    plain = rev.plain(_marked(ev.evt_gateway_update_failed, "fleet"))
    assert rev.plain(own.SERVER_CHAT) in plain and "data-ref" not in plain


# ── резерв ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("variant", ["dead", "seen"])
@pytest.mark.parametrize("since", [True, False])
def test_users_moved_is_the_same_as_before(variant, since):
    f = _sample(ev.evt_gateway_users_moved_to_reserve, variant)
    if not since:
        f.pop("since")
    assert _marked(ev.evt_gateway_users_moved_to_reserve, variant, f) == reserve_gw.gateway_moved(
        f["reserve"], variant, f.get("since", ""), record=f["record"], ip=f["address"])


def test_move_failed_and_tg_via_are_the_same_as_before():
    f = _sample(ev.evt_gateway_reserve_move_failed)
    assert _marked(ev.evt_gateway_reserve_move_failed) == reserve_gw.gateway_move_failed(
        f["reserve"], f["since"], f["reason"])
    f = _sample(ev.evt_gateway_tg_via_reserve)
    assert _marked(ev.evt_gateway_tg_via_reserve) == reserve_gw.gateway_tg_via(f["server"], f["reserve"], f["since"])
    f.pop("reserve")
    assert _marked(ev.evt_gateway_tg_via_reserve, fields=f) == reserve_gw.gateway_tg_via(f["server"], "", f["since"])
