"""Доступ через шлюзы на главной администратора: состояние в заголовке блока и строки шлюзов (`render/panel/admin`).

Цена ошибки: администратор не видит, какой шлюз лежит, или при живом резерве не находит, как перевести на него трафик.
"""
from __future__ import annotations

import pytest

from awgbot.render.panel import admin as words
from awgbot.render.textfmt import rich

A = words.Gw(slot=1, name="NASPi", ping=12)
B = words.Gw(slot=2, name="Pi4", label="офис", ping=30, bad_for=300)
SWITCH = "<SWITCH>"


def _gws(active, *standby) -> words.Gateways:
    return words.Gateways(active, list(standby))


@pytest.mark.parametrize("rf, gateways, want", [
    ("up", _gws(A), "🟢 работает · NASPi"),
    ("up", _gws(A, (B, "alive")), "🟢 работает · NASPi · резерв жив"),
    ("up", _gws(A, (B, "checking")), "🟢 работает · NASPi · резерв проверяется"),
    ("up", _gws(A, (B, "silent")), "🟡 работает · NASPi · резерв не отвечает"),
    ("up", _gws(None), "🟢 работает"),
    ("down", _gws(B), "🔴 недоступен · Pi4 (офис) не отвечает"),
    ("down", _gws(B, (A, "alive")), "🔴 недоступен · Pi4 (офис) не отвечает, резерв жив"),
    ("down", _gws(B, (A, "silent")), "🔴 недоступен · не отвечают оба шлюза"),
    ("down", _gws(B, (A, "checking")), "🔴 недоступен · Pi4 (офис) не отвечает"),
    ("down", _gws(B, (A, "silent"), (A, "silent")), "🔴 недоступен · не отвечают шлюзы (3)"),
    ("down", _gws(None), "🔴 недоступен"),
    ("down", _gws(None, (A, "silent"), (B, "alive")), "🔴 недоступен · NASPi не отвечает, резерв жив"),
    ("broken", _gws(A, (B, "silent")), "🔴 не удалось развернуть"),
])
def test_the_title_says_the_state_and_who_is_to_blame(rf, gateways, want):
    assert words.rf_state(rf, gateways) == want


def _values(rf, gateways, switch="") -> list[str]:
    return [v for _k, v in words.gateway_facts(rf, gateways, switch)]


def test_every_gateway_has_its_row_with_the_answer_time_or_the_silence():
    assert _values("up", _gws(A, (B, "alive"))) == ["🟢 активен · 12 мс", "🟢 резерв · 30 мс"]
    assert _values("up", _gws(A, (B, "silent"))) == ["🟢 активен · 12 мс", "🔴 резерв, не отвечает 5 мин"]
    assert _values("up", _gws(A, (B, "checking")))[1] == "🟡 резерв, проверка связи"
    assert _values("down", _gws(B)) == ["🔴 активен, не отвечает 5 мин"]


def test_a_gateway_never_measured_shows_neither_zero_nor_none():
    bare = words.Gw(slot=3, name="Новый")
    assert _values("up", _gws(bare, (bare, "silent"))) == ["🟢 активен", "🔴 резерв, не отвечает"]


def test_switching_is_offered_only_at_a_live_reserve():
    assert _values("down", _gws(B, (A, "alive")), SWITCH)[1].endswith(f" · {SWITCH}")
    assert SWITCH not in "".join(_values("down", _gws(B, (A, "silent")), SWITCH))


def test_the_name_is_a_door_and_a_nameless_slot_is_its_number():
    door, _ = words.gateway_facts("up", _gws(words.Gw(slot=2, name="a<b")), "")[0]
    assert 'data="go:gw-2"' in door and "a&lt;b" in door
    assert "шлюз 7" in words.gateway_facts("up", _gws(words.Gw(slot=7)), "")[0][0]


def test_hidden_access_is_no_block_and_a_broken_one_lists_no_gateways():
    assert words.rf_fold("", _gws(A), "", "<ROW>") == ""
    row = rich.row(rich.button("r", "x:r"))
    broken = words.rf_fold("broken", _gws(A, (B, "silent")), "", row)
    assert "<table" not in broken and "NASPi" not in broken and row in broken
