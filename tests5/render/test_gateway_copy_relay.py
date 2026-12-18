"""Шаблон исхода передачи резервной копии сервера из чата бота шлюза: удача, отказ сервера с кодом, обрыв, молчание.

Цена ошибки: «всё ушло, ответа нет» звучит как обрыв — человек шлёт копию снова, хотя сервер уже спрашивает в чате
своего бота; отказ без кода звучит пустыми скобками; код сервера не экранирован.
"""
from __future__ import annotations

from datetime import timedelta, timezone
from typing import get_args

from awgbot.proto import events as ev
from awgbot.proto.events_load import catalog
from awgbot.agent.wire.gwchan import reasons
from awgbot.render import events, restore
from awgbot.render.gateway import server

TZ = timezone(timedelta(hours=3))
KIND = ev.evt_gateway_copy_relay


def _shown(variant: str, fields: dict) -> str:
    known = set(catalog()[KIND].resolved(variant).fields)
    assert set(fields) <= known, sorted(set(fields) - known)
    tmpl = events.find(KIND, variant, "admin")
    assert tmpl is not None, variant
    return tmpl.marked(fields, TZ)


def test_the_server_bot_is_a_link_label_in_three_outcomes():
    """«Бот сервера AWG» — меткой ссылки (бот разворачивает её в ссылку на чат бота сервера), а не простым текстом."""
    for got in (_shown("done", {}), _shown("failed", {"reason": "cut"}), _shown("failed", {"reason": "no_answer"})):
        assert server.SERVER_CHAT in got, got


def test_every_server_refusal_has_words_and_no_bare_code():
    seen = set()
    for code in get_args(reasons.RstWhy):
        got = _shown("failed", {"reason": "refused", "code": code})
        assert got.startswith(server.RELAY_REFUSED + ": ") and "<code>" + code not in got, (code, got)
        assert code not in server.RST_WHY or got.endswith(server.RST_WHY[code]), (code, got)
        seen.add(got)
    assert len(seen) >= len(get_args(reasons.RstWhy)) - 1, "у кодов отказа слова совпадают"


def test_a_rate_refusal_names_the_seconds():
    got = _shown("failed", {"reason": "refused", "code": "rate", "n": 42})
    assert got == f"{server.RELAY_REFUSED}: {server.RST_RATE.format(n=42)}", got
    assert "42" in got and got != _shown("failed", {"reason": "refused", "code": "rate", "n": 43})


def test_an_unreadable_copy_says_why_in_the_restore_words():
    got = _shown("failed", {"reason": "refused", "code": "unreadable", "k": "not_backup"})
    assert restore.inspect_why("not_backup") in got
    phrase = _shown("failed", {"reason": "refused", "code": "unreadable", "k": "wrong_phrase"})
    assert f"<code>{server.esc(server._TERMINAL)}</code>" in phrase
    assert phrase != got
    other = _shown("failed", {"reason": "refused", "code": "unreadable", "k": "no_such_reason"})
    assert other == f"{server.RELAY_REFUSED}: {server.RST_UNREADABLE}"


def test_each_outcome_has_its_own_words():
    got = [_shown("done", {}), _shown("failed", {"reason": "refused", "code": "rate"}),
           _shown("failed", {"reason": "cut"}), _shown("failed", {"reason": "no_answer"})]
    assert all(got) and len(set(got)) == 4, got
    assert got[0] == server.RELAY_DONE
    assert got[2] == server.RELAY_CUT and got[3] == server.RELAY_NO_ANSWER
    assert not any(g.endswith(".") for g in got)


def test_a_refusal_without_a_code_is_without_a_cause():
    got = _shown("failed", {"reason": "refused"})
    assert got == f"{server.RELAY_REFUSED}: {server.RST_UNNAMED}" and "None" not in got
