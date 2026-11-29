"""Словарь роли установки: перевод данных кнопок разделов.

Свойства: у шлюза упаковка и разбор взаимно обратны на всех разосланных именах (`_GW_OPEN`,
`_GW_KEYED`, `_GW_DO`) и на общем правиле; данные кнопок шлюза и разделов сервера из эталонов 4.2.0
(снимок `fixtures/callbacks-420.txt`) разбираются и упаковываются обратно байт в байт, а не
разбираются только кнопки панели шлюза, которых переводчик не ведёт; чужой префикс — `None`; роль —
по слову привета.

Цена ошибки: кнопка настроек, оставшаяся в чате от прежней сборки, ведёт не в тот раздел или
падает в «устаревшую».
"""
from __future__ import annotations

from pathlib import Path

import pytest

from awgbot.bot import roles
from awgbot.bot.callbacks import GwCB, Menu

FIXTURE = Path(__file__).parent / "fixtures" / "callbacks-420.txt"
GW = roles.GATEWAY.cb
MAIN = roles.MAIN.cb


def _lines(prefix: str) -> list[str]:
    return [s for s in FIXTURE.read_text(encoding="utf-8").splitlines()
            if s.startswith(prefix) and not s.startswith("#")]


@pytest.mark.parametrize("sec", sorted(roles._GW_OPEN))
@pytest.mark.parametrize("key", ["", "app.k"])
def test_gateway_open_round_trip(sec, key):
    assert GW.parse(GW.pack(sec, "open", key).pack()) == (sec, "open", key, "")


@pytest.mark.parametrize("act", sorted(roles._GW_KEYED))
def test_gateway_keyed_round_trip_leaves_the_section_to_the_key(act):
    assert GW.parse(GW.pack("notify", act, "app.k").pack()) == ("", act, "app.k", "")


@pytest.mark.parametrize("sec, key", sorted(roles._GW_DO))
@pytest.mark.parametrize("val", ["", "3"])
def test_gateway_do_round_trip(sec, key, val):
    assert GW.parse(GW.pack(sec, "do", key, val).pack()) == (sec, "do", key, val)


def test_gateway_updates_notify_toggle_round_trip():
    packed = GW.pack("upd", "toggle", "notify").pack()
    assert packed == GwCB(action="upd_toggle").pack()
    assert GW.parse(packed) == ("upd", "toggle", "notify", "")


@pytest.mark.parametrize("args", [("lan", "pick", "k", "v"), ("lan", "pick", "k", ""), ("mon", "do", "x", "")])
def test_gateway_general_rule_round_trip(args):
    packed = GW.pack(*args).pack()
    assert GwCB.unpack(packed).action == f"{args[0]}/{args[1]}"
    assert GW.parse(packed) == args


def _panel_action(line: str) -> bool:
    a = GwCB.unpack(line).action
    return (a != "upd_toggle" and a not in roles._GW_OPEN_R and a not in roles._GW_KEYED_R
            and a not in roles._GW_DO_R and "/" not in a)


def test_gateway_buttons_of_the_release_parse_and_pack_back():
    lines = _lines("gw:")
    parsed = [s for s in lines if not _panel_action(s)]
    assert len(parsed) >= 20, "снимок без данных кнопок разделов шлюза"
    for s in lines:
        got = GW.parse(s)
        if _panel_action(s):
            assert got is None, s
        else:
            assert got is not None and GW.pack(*got).pack() == s, s


def test_server_buttons_of_the_release_parse_and_pack_back():
    lines = _lines("set:")
    assert len(lines) >= 20, "снимок без данных кнопок разделов сервера"
    for s in lines:
        got = MAIN.parse(s)
        assert got is not None and MAIN.pack(*got).pack() == s, s


@pytest.mark.parametrize("cb, data", [(MAIN, "gw:panel:"), (MAIN, "m:main"), (MAIN, None), (MAIN, ""),
                                      (GW, "set:root:open::"), (GW, "m:main"), (GW, None), (GW, "gw")])
def test_foreign_prefix_is_none(cb, data):
    assert cb.parse(data) is None


def test_menu_is_the_role_main():
    assert MAIN.menu() == Menu(action="main")
    assert GW.menu() == GwCB(action="panel")


def test_role_by_hello_word():
    assert roles.of("server") is roles.MAIN
    assert roles.of("gateway") is roles.GATEWAY
    assert roles.of("client") is None and roles.of("") is None
