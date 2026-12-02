"""Перечень принятых отличий корпуса восстановления 4.2.0 (`corpus.ALLOWED`): правило прикрывает ровно то, что
принято, — свои сценарии, свои пути и, если названы поля, только эти поля значения.

Цена ошибки: правило шире принятого молча прикрывает настоящую ошибку слияния — копия настроек шлюза у снятого
слота или блок из копии, потерявший счёт трафика, проходят корпус зелёными.
"""
from __future__ import annotations

import copy
import json
from typing import Any

from tests5.fixtures.restore420 import corpus, scenarios


def _state(name: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Проекция эталона сценария (копией, чтобы правка не задела другие тесты) и её ключи состояния."""
    got = copy.deepcopy(corpus.projection(name))
    return got, got.setdefault("state", {})


def test_a_removed_slot_with_a_copy_of_the_gateway_settings_is_reported():
    sc = scenarios.by_name("clean_removed")
    [slot] = [n for n, case in sc.cases if case == "removed"]
    got, state = _state(sc.name)
    path = f"gwkeep_{slot}"
    assert path not in state, "эталон снятого слота сам несёт копию настроек — тест ничего не проверит"
    state[path] = json.dumps({"v": 1, "at": "2026-11-01T00:00:00+03:00", "hash": "copy", "items": {}})
    wrong = corpus.diff(sc.name, got, prefixes=("state",))
    assert [line for line in wrong if f"state/{path}:" in line], wrong


def test_a_block_from_the_copy_differs_only_without_the_mark_of_the_question():
    sc = scenarios.by_name("clean_restored")
    [slot] = [n for n, case in sc.cases if case == "restored"]
    path = f"gwkeep_{slot}"
    got, state = _state(sc.name)
    block = json.loads(state[path])
    assert "offer" in block and "traffic" in block, "эталон без пометки или без счёта — тест ничего не проверит"

    plain = {k: v for k, v in block.items() if k not in ("offer", "offer_from")}
    state[path] = json.dumps(plain)
    assert corpus.diff(sc.name, got, prefixes=("state",)) == []

    state[path] = json.dumps({**plain, "traffic": {"rx": block["traffic"].get("rx", 0) + 1}})
    wrong = corpus.diff(sc.name, got, prefixes=("state",))
    assert [line for line in wrong if f"state/{path}:" in line], wrong


def test_an_accepted_difference_in_fields_compares_the_rest_of_the_value():
    rule = corpus.Allowed(("s_*",), ("p",), "причина", fields=("offer",))
    with_mark, plain = json.dumps({"x": 1, "offer": "a"}), json.dumps({"x": 1})
    assert rule.accepts("s_1", "p", with_mark, plain)
    assert not rule.accepts("s_1", "p", with_mark, json.dumps({"x": 2}))
    assert not rule.accepts("t_1", "p", with_mark, plain), "чужой сценарий"
    assert not rule.accepts("s_1", "q", with_mark, plain), "чужой путь"
    assert not rule.accepts("s_1", "p", "<нет>", plain), "значение не объект — сравнивается целиком"
    assert not rule.accepts("s_1", "p", "a", "b")
    assert rule.accepts("s_1", "p", "a", "a")


def test_an_accepted_difference_without_fields_takes_the_whole_value():
    rule = corpus.Allowed(("s_*",), ("p",), "причина")
    assert rule.accepts("s_1", "p", "a", "b") and rule.accepts("s_1", "p", "<нет>", json.dumps({"x": 1}))
    assert not rule.accepts("t_1", "p", "a", "b")
