"""Возраст рукопожатия на панели шлюза — на момент замера линка: разница двух моментов агента, а не «сейчас» минус
момент рукопожатия.

Цена ошибки: от «сейчас» живой линк к концу периода монитора выглядел бы старше порога («🟢 4 мин» при пороге 5 мин),
а возраст не совпадал бы с порогом, по которому агент назвал линк живым.
"""
from __future__ import annotations

from awgbot.agent.gw.host.model import Link
from awgbot.bot.handlers.gateway.panel import _age

AT = "2026-09-15T12:00:00+05:00"


def _link(handshake_at: str | None, at: str = AT) -> Link:
    return Link(up=True, alive=True, handshake="fresh", rx=0, tx=0, addr=None, peer=None,  # type: ignore[arg-type]
                month="2026-09", month_rx=0, month_tx=0, at=at, handshake_at=handshake_at)  # type: ignore[arg-type]


def test_the_age_is_taken_at_the_moment_of_the_link_measure():
    assert _age(_link("2026-09-15T11:59:20+05:00")) == 40


def test_moments_in_different_zones_give_the_same_age():
    assert _age(_link("2026-09-15T09:59:20+03:00")) == 40


def test_no_handshake_has_no_age():
    assert _age(_link(None)) is None
