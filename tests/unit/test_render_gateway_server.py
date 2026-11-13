"""Шаблоны событий сервера AWG о своих слотах (`render/gateway/server`, `render/gateway/drift`):
прежние функции текста и строки модулей слотов отдают ровно то, что шаблон тройки рисует на
образце полей каталога, — имя слота прежней разметкой (ссылка на карточку по имени бота
сервера), бот шлюза — ссылкой на его чат, «весь список» — на экран расхождения.

Цена ошибки: администратор получает о шлюзе не те слова и ссылки, что раньше (набор
обновлений, смена ключей линка, подключение командой, расхождение конфигурации), — а
вычитка видела прежнее.
"""
from __future__ import annotations

import html
import types

import pytest

from awgbot.proto import events as ev
from awgbot.proto import events_load
from awgbot.render import events as rev
from awgbot.render import words
from awgbot.render.gateway import drift as dw
from awgbot.render.gateway import server as sw
from awgbot.util import timeutil

pytestmark = pytest.mark.unit

BOT = "awg_test_bot"
GW_BOT = "gw_test_bot"


def _sample(kind: str, variant: str = "") -> dict:
    return events_load.catalog()[kind].sample(variant)


def _marked(kind: str, variant: str = "", fields: dict | None = None) -> str:
    tpl = rev.find(kind, variant, "admin")
    assert tpl is not None, f"нет шаблона {kind}.{variant}"
    return tpl.marked(fields if fields is not None else _sample(kind, variant), timeutil.TZ)


def _href(kind: str, ident: int) -> str | None:
    if kind == "drift":
        return f"https://t.me/{BOT}?start=list-drift-{ident}"
    if kind == "gateway_bot":
        return f"https://t.me/{GW_BOT}"
    return words.t_me(BOT)(kind, ident)


def _shown(marked: str) -> str:
    return rev.resolve_refs(marked, _href)


def _gw_link(slot: dict) -> str:
    """Имя слота в уведомлении модуля слотов: ссылка на карточку."""
    return f'<a href="https://t.me/{BOT}?start=gw-{slot["id"]}">{html.escape(slot["name"], quote=False)}</a>'


@pytest.mark.parametrize("bot", ["", BOT])
def test_fleet_notes_are_the_same_as_before(bot):
    from awgbot.domain.notices import fleet as nf
    for kind, variant, old in ((ev.evt_gateway_caught_up, "", nf.gw_caught_up),
                               (ev.evt_gateway_followed, "up", nf.gw_followed_up),
                               (ev.evt_gateway_followed, "down", nf.gw_followed_down)):
        f = dict(_sample(kind, variant), label="дача")
        got = words.linked(_marked(kind, variant, f), bot)
        assert got == old(f["slot"]["name"], "дача", f["version"], slot=f["slot"]["id"], bot_username=bot)
    for tries in (1, 2, 5):
        f = dict(_sample(ev.evt_gateway_catchup_failed, "retry"), tries=tries, reason="a <b>", label="")
        assert words.linked(_marked(ev.evt_gateway_catchup_failed, "retry", f), bot) == nf.gw_catchup_failed(
            f["slot"]["name"], "", f["version"], "a <b>", tries, slot=f["slot"]["id"], bot_username=bot)
    f = _sample(ev.evt_gateway_catchup_failed, "final")
    assert words.linked(_marked(ev.evt_gateway_catchup_failed, "final"), bot) == nf.gw_catchup_given_up(
        f["slot"]["name"], f["label"], f["version"], f["reason"], slot=f["slot"]["id"], bot_username=bot)


def test_slot_notes_have_the_words_of_the_slot_modules():
    for kind, variant, fn in ((ev.evt_gateway_rekey_failed, "commit_failed", sw.rekey_commit_failed),
                              (ev.evt_gateway_rekey_failed, "timeout", sw.rekey_timeout),
                              (ev.evt_gateway_rekey_failed, "restart", sw.rekey_restart),
                              (ev.evt_gateway_rekey_declined, "", sw.rekey_declined),
                              (ev.evt_gateway_rekey_done, "", sw.rekey_done),
                              (ev.evt_gateway_rekey_expired, "", sw.rekey_expired),
                              (ev.evt_gateway_config_drift_cleared, "", sw.drift_cleared),
                              (ev.evt_gateway_uplink_declined, "", sw.uplink_declined)):
        f = _sample(kind, variant)
        assert _shown(_marked(kind, variant)) == fn(_gw_link(f["slot"]))
    for variant, fn in (("not_raised", sw.rekey_not_raised), ("refused", sw.rekey_refused)):
        for reason in ("", "a <b> & c"):
            f = dict(_sample(ev.evt_gateway_rekey_failed, variant), reason=reason)
            assert _shown(_marked(ev.evt_gateway_rekey_failed, variant, f)) == fn(_gw_link(f["slot"]), reason)
    f = _sample(ev.evt_gateway_token_apply_failed)
    assert _shown(_marked(ev.evt_gateway_token_apply_failed)) == sw.token_apply_failed(_gw_link(f["slot"]),
                                                                                        f["reason"])
    f = _sample(ev.evt_gateway_link_port_changed_outside)
    assert _shown(_marked(ev.evt_gateway_link_port_changed_outside)) == sw.port_changed(
        _gw_link(f["slot"]), f["port"], f["agreed"], f["iface"])
    from awgbot.agent.slots.rekey import _i1
    assert _marked(ev.evt_gateway_link_i1_missing, fields={}) == _i1.T_L2


@pytest.mark.parametrize("bot", [None, {"username": GW_BOT}, {"username": GW_BOT, "name": "Бот <x>"}])
def test_gateway_installed_is_the_same_as_before(bot):
    from awgbot.bot.texts.routing import access
    f = dict(_sample(ev.evt_gateway_installed), slot={"id": 3, "name": 'Pi4 "дача" <x>'})
    f = {k: v for k, v in f.items() if k not in ("gateway_bot", "gateway_bot_name")}
    if bot:
        f["gateway_bot"] = bot["username"]
        if "name" in bot:
            f["gateway_bot_name"] = bot["name"]
    assert _shown(_marked(ev.evt_gateway_installed, fields=f)) == access.gateway_installed_text(f["slot"]["name"], bot)


@pytest.mark.parametrize("replace", [False, True])
@pytest.mark.parametrize("removed", [False, True])
def test_join_not_finished_is_the_same_as_before(replace, removed):
    from awgbot.bot.texts.routing import join
    from awgbot.domain.notices.backup import gw_ref
    base = {"slot": {"id": 2, "name": "Pi<4>"}, "replace": replace, "removed": removed}
    st = {"name": "Pi<4>", "slot": 2, "kind": "replace" if replace else "new",
          "ref": gw_ref("Pi<4>", "", slot=0 if removed else 2, bot_username=BOT)}
    for until in ("2025-01-15T13:07:00+03:00", timeutil.to_iso(timeutil.now())):
        f = dict(base, until=until)
        assert _shown(_marked(ev.evt_gateway_join_failed, "expired", f)) == join.join_expired(dict(st, expires=until))
    assert _shown(_marked(ev.evt_gateway_join_failed, "stuck", base)) == join.join_stuck(st)
    assert _shown(_marked(ev.evt_gateway_join_failed, "stale", base)) == join.join_stale(st)
    f = dict(base, reason='x "q" <y>')
    assert _shown(_marked(ev.evt_gateway_join_failed, "revert_failed", f)) == join.join_revert_failed(st, 'x "q" <y>')


def _drift_link(slot: int, label: str) -> str:
    return f'<a href="https://t.me/{BOT}?start=list-drift-{slot}">{label}</a>'


@pytest.mark.parametrize("n_admin", [0, 1, 25])
@pytest.mark.parametrize("cut", [False, True])
def test_config_drift_is_the_same_as_before(n_admin, cut):
    """Текст расхождения модуля линка (`_drift.text` с прежними портами) — тот же, что
    шаблон рисует из полей: строки значений, отказ шлюза, группы устройств администратора."""
    from awgbot.agent.slots.link import _drift
    f = dict(_sample(ev.evt_gateway_config_drift), cut=cut, reason="DUMMY <why>")
    addrs = [f"203.0.113.{k + 1}" for k in range(n_admin)]
    f.update(admin_missing=addrs, admin_missing_names=[f"Dev {k}" if k % 2 else "" for k in range(n_admin)],
             admin_gone=addrs[:2], admin_gone_names=["", "Old"][:len(addrs[:2])])
    left = [(k, h, s, g) for k, h, s, g in zip(f["keys"], f["changed"], f["server"], f["gateway"])]
    slot = f["slot"]

    def admin_lines(g, limit=None):
        def more(n):
            return _drift_link(slot["id"], f"и ещё {n}")
        out = dw.admin_group(addrs, dict(zip(addrs, f["admin_missing_names"])), dw.ADMIN_MISSING,
                             dw.DRIFT_MAX_LINES, more)
        return out + dw.admin_group(addrs[:2], dict(zip(addrs[:2], f["admin_gone_names"])), dw.ADMIN_GONE,
                                    dw.DRIFT_MAX_LINES, more)
    h = types.SimpleNamespace(gw_link=lambda g: _gw_link(slot), drift_admin_lines=admin_lines)
    nb = types.SimpleNamespace(gwcfg_ack=lambda sid: {"failed": {"env": "DUMMY <why>"}},
                               link=lambda payload, label: f'<a href="https://t.me/{BOT}?start={payload}">{label}</a>')
    m = types.SimpleNamespace(p=types.SimpleNamespace(nb=nb, h=h))
    full = [(k, hu, s + ("…" if cut and k != "ADMIN_IPS" else ""), g) for k, hu, s, g in left]
    old = _drift.text(m, types.SimpleNamespace(id=slot["id"]), left, full)
    assert _shown(_marked(ev.evt_gateway_config_drift, fields=f)) == old


def test_drift_lines_of_the_channel_are_the_ones_of_the_template_words():
    from awgbot.domain.services import gwchannel
    rows = [("LAN_MODE", "Режим", "1", ""), ("LAN_SUBNETS", "Подсети <x>", "192.0.2.0/24", "")]
    for flag in (True, False):
        assert gwchannel.drift_lines(rows, html=flag) == dw.drift_lines(rows, flag)


def test_what_waits_on_a_gateway_without_its_own_channel_names_the_command_of_the_gateway():
    """Новые слова сервера о слоте шлюза без бота: что ждёт решения на шлюзе и сколько там
    непрочитанного — с командой, которой это смотрят на шлюзе, без точки в конце."""
    link = "<a>G</a>"
    for section in sw.AWAITED:
        got = sw.answer_awaited(link, section)
        assert got.startswith(f"⏳ {link}: ") and got.endswith(sw.ASK_ON_GW) and not got.endswith(".")
    assert sw.answer_awaited(link, "uplink", "ab<12").endswith("· отпечаток <code>ab&lt;12</code>")
    forms = {n: sw.notices_unread(link, n) for n in (1, 2, 5, 21, 111)}
    assert "1 уведомление ждёт прочтения" in forms[1] and "2 уведомления ждут прочтения" in forms[2]
    assert "5 уведомлений ждут прочтения" in forms[5] and "21 уведомление ждёт прочтения" in forms[21]
    assert "111 уведомлений ждут прочтения" in forms[111]
    assert all(v.endswith(sw.PENDING_ON_GW) for v in forms.values())
