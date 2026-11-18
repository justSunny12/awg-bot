"""Самопроверка узких дополнений обвязки области: подставной вызываемый порт и игрушечный договор правил.

Цена ошибки: подставной порт отвечает не то, что задал тест (или молча отвечает незаданным), — тесты
модулей проверяют выдумку; игрушечный договор теряет операцию — проверка правила идёт мимо него.
"""
from __future__ import annotations

import pytest

from awgbot.proto.errors import ApiError
from tests5.kit import Unprogrammed

from .access._make import TOY, Toy, toy_ops, toy_rules
from .identity._make import CallPort


def test_a_call_port_answers_in_order_and_keeps_the_last():
    port = CallPort("p").answer(1).answer(2)
    assert [port("a"), port("b"), port("c")] == [1, 2, 2]
    assert port.calls == [("a",), ("b",), ("c",)]


def test_a_call_port_without_an_outcome_fails_the_test():
    with pytest.raises(Unprogrammed):
        CallPort("p")(1)


def test_a_call_port_refuses_raises_and_answers_with_a_function():
    assert CallPort("p").answer_with(lambda x, y: x + y)(2, y=3) == 5
    with pytest.raises(ApiError) as e:
        CallPort("p").refuse("failed", {"why": "target_gone"})()
    assert (e.value.name, e.value.data) == ("failed", {"why": "target_gone"})
    with pytest.raises(KeyError):
        CallPort("p").raises(KeyError("x"))()


def test_reset_forgets_the_outcomes_and_keeps_the_calls():
    port = CallPort("p").answer(1)
    port(0)
    port.reset().answer(9)
    assert port(0) == 9 and len(port.calls) == 2
    with pytest.raises(Unprogrammed):
        port.reset()(0)


def test_the_toy_contract_has_a_rule_and_an_op_for_every_method():
    names = {f"{TOY}.{n}" for n in dir(Toy) if not n.startswith("_")}
    assert set(toy_rules()) == names == set(toy_ops())
    assert f"{TOY}.chat_act" not in toy_rules(drop=("chat_act",))
