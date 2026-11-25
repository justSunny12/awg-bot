"""Слово `quorum` гостевому экземпляру: признак «кворум линии включён» на проводе — только логическое значение,
и логическое значение не проходит на месте целого."""
from __future__ import annotations

from typing import Any

import pytest

from awgbot.agent.reserve.guest.ctl import forms

from ._make import TIMING, link, pump_quiet

QUO: dict[str, Any] = {"l": "gw1", "members": ("gw1",), "timing": TIMING, "port": 8790}
OUT_OF_SHAPE: list[tuple[str, dict[str, Any]]] = [
    ("null", {"active": None}),
    ("text", {"active": "yes"}),
    ("zero", {"active": 0}),
    ("one", {"active": 1}),
    ("port-true", {"active": True, "port": True}),
    ("port-false", {"active": False, "port": False}),
]


def _injected(args: dict[str, Any]) -> Any:
    ln = link()
    ln.guest_conn.inject(forms.pack("quorum", args))
    pump_quiet(ln.pump_guest)
    return ln


@pytest.mark.parametrize("extra", [c[1] for c in OUT_OF_SHAPE], ids=[c[0] for c in OUT_OF_SHAPE])
def test_a_quorum_word_with_a_value_of_another_type_is_not_executed(extra: dict[str, Any]) -> None:
    """Цена ошибки: ноль читается как «выключен» и снимает с гостя машину лидера, пустое значение — как «включён»;
    логическое значение на месте порта открывает ответчик на порту 1."""
    assert _injected({**QUO, **extra}).guest.calls == []


@pytest.mark.parametrize("active", [True, False])
def test_the_same_line_with_a_flag_is_executed(active: bool) -> None:
    """Контроль к отказам: та же строка с годным признаком до гостя доходит — отказ выше не от вброса."""
    ln = _injected({**QUO, "active": active})
    assert ln.guest.ops() == ["quorum"]
    got = ln.guest.calls[0][1]
    assert got["active"] is active and type(got["port"]) is int
