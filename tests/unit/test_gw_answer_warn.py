"""Ответ с терминала шлюза, принятый с оговоркой (awgbot/agent/gw/ops.py,
tools/ask.py): значение с сервера записано, а проверка после применения не
прошла — почта сохранена, вход в ящик не вышел.

Цена ошибки: команда говорит «принято» о ящике, который не работает, — человек у
терминала уходит, а аварийный выход по почте на шлюзе молча не действует (в чате
бота шлюза об этом говорится сразу); оговорка, показанная при отказе от
присланного или при удачной проверке, — ложная тревога.
"""
from __future__ import annotations

from typing import Any

import pytest

from awgbot.agent.gw.model import Answer
from awgbot.agent.gw.ops import Gw
from tools import agentcli, ask

pytestmark = pytest.mark.unit

WHY = "DUMMY-why"
SEEN = "ab12"


class _Cfg:
    """Документ конфигурации: отвечает заданной памяткой, ответ серверу копит."""

    def __init__(self, note: dict[str, Any]) -> None:
        self.note = note
        self.acks: list[dict[str, Any]] = []
        self.rekey = None

    def questions(self) -> list[str]:
        return ["mail"]

    def answer(self, section: str, accept: bool) -> dict[str, Any]:
        return {"ok": True, "section": section, "accepted": accept, "note": self.note, "gen": 1, "hash": "h",
                "print": "p"}

    def answer_ack(self, got: dict[str, Any]) -> dict[str, Any]:
        return {"gen": got["gen"]}

    def ack_pending_put(self, ack: dict[str, Any]) -> None:
        self.acks.append(ack)


class _Asked:
    server_print = SEEN


def _gw(note: dict[str, Any], monkeypatch) -> tuple[Gw, _Cfg]:
    cfg = _Cfg(note)
    monkeypatch.setattr(Gw, "_question", lambda self, section: _Asked())       # вопрос стоит, человек его видел
    return Gw(clock=object(), cfg=cfg, keep=None, host=object(), mon=object()), cfg     # type: ignore[arg-type]


def test_accepted_mail_that_does_not_log_in_is_ok_with_the_reason(monkeypatch):
    gw, cfg = _gw({"state": "fail", "why": WHY}, monkeypatch)
    got = gw.answer("mail", SEEN, True)
    assert got == Answer(state="ok", section="mail", accepted=True, why=WHY)
    assert cfg.acks == [{"gen": 1}], "ответ серверу уходит: почта записана"


@pytest.mark.parametrize("note, accept", [({"state": "ok"}, True), ({}, True), ({"state": "fail", "why": WHY}, False)],
                         ids=["checked", "no-note", "kept-own"])
def test_no_reason_without_a_failed_check_of_an_accepted_value(note, accept, monkeypatch):
    gw, _cfg = _gw(note, monkeypatch)
    got = gw.answer("mail", SEEN, accept)
    assert got.state == "ok" and got.why == ""


def test_the_terminal_says_the_reason_and_still_exits_ok():
    plain = ask.outcome(Answer(state="ok", section="mail", accepted=True))
    warned = ask.outcome(Answer(state="ok", section="mail", accepted=True, why=WHY))
    assert warned[0] == agentcli.RC_OK == plain[0], "значение записано — код успеха"
    assert WHY in warned[1] and warned[1] != plain[1] and warned[1].startswith("⚠️")
    kept = ask.outcome(Answer(state="ok", section="mail", accepted=False))
    assert WHY not in kept[1]
