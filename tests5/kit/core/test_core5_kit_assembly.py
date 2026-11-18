"""Сборка службы хоста в обвязке: у каждого модуля договора есть тело.

Цена ошибки: при делении модуля его `build.py` переименован или пропал — обвязка молча ставит заместителя,
договорные тесты модуля (классы клиентов) остаются зелёными, а исполнения модуля в сборке нет вовсе.
"""
from __future__ import annotations

from tests5.kit.core import assembly, contract


def test_every_host_service_module_has_its_build():
    assert assembly.ABSENT == frozenset(), \
        f"у модулей службы хоста нет сборки (build.py) — на их месте заместитель: {sorted(assembly.ABSENT)}"


def test_every_module_of_the_contract_is_present():
    assert contract.MODULES, "перечень модулей службы хоста пуст — проверять нечего"
    assert assembly.PRESENT == frozenset(contract.MODULES), "перечень собранных модулей не совпадает с договором"
