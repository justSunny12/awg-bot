"""Шаблон исхода передачи резервной копии сервера из чата бота шлюза: удача, отказ сервера с кодом, обрыв, молчание.

Цена ошибки: «всё ушло, ответа нет» звучит как обрыв — человек шлёт копию снова, хотя сервер уже спрашивает в чате
своего бота; отказ без кода звучит пустыми скобками; код сервера не экранирован.
"""
from __future__ import annotations

from datetime import timedelta, timezone

from awgbot.proto import events as ev
from awgbot.proto.events_load import catalog
from awgbot.render import events
from awgbot.render.gateway import server

TZ = timezone(timedelta(hours=3))
KIND = ev.evt_gateway_copy_relay


def _shown(variant: str, fields: dict) -> str:
    known = set(catalog()[KIND].resolved(variant).fields)
    assert set(fields) <= known, sorted(set(fields) - known)
    tmpl = events.find(KIND, variant, "admin")
    assert tmpl is not None, variant
    return tmpl.marked(fields, TZ)


def test_each_outcome_has_its_own_words():
    got = [_shown("done", {}), _shown("failed", {"reason": "refused", "code": "rate"}),
           _shown("failed", {"reason": "cut"}), _shown("failed", {"reason": "no_answer"})]
    assert all(got) and len(set(got)) == 4, got
    assert got[0] == server.RELAY_DONE
    assert got[2] == server.RELAY_CUT and got[3] == server.RELAY_NO_ANSWER
    assert not any(g.endswith(".") for g in got)


def test_a_refusal_names_the_server_code():
    got = _shown("failed", {"reason": "refused", "code": "rate"})
    assert got.startswith(server.RELAY_REFUSED) and "<code>rate</code>" in got


def test_a_refusal_without_a_code_has_no_empty_brackets():
    got = _shown("failed", {"reason": "refused"})
    assert got == server.RELAY_REFUSED and "<code>" not in got and "None" not in got
