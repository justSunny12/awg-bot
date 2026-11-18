"""Самопроверка узкого дополнения обвязки области: игрушечный договор правил.

Цена ошибки: игрушечный договор теряет операцию — проверка правила идёт мимо него. (Подставной вызываемый
порт — общая обвязка, его самопроверка — `tests5/kit/test_neighbour.py`.)
"""
from __future__ import annotations

from .access._make import TOY, Toy, toy_ops, toy_rules


def test_the_toy_contract_has_a_rule_and_an_op_for_every_method():
    names = {f"{TOY}.{n}" for n in dir(Toy) if not n.startswith("_")}
    assert set(toy_rules()) == names == set(toy_ops())
    assert f"{TOY}.chat_act" not in toy_rules(drop=("chat_act",))
