"""Сборка службы хоста в обвязке: у каждого модуля договора есть тело, модуль без сборки ничем не
подменяется.

Цена ошибки: при делении модуля его `build.py` переименован или пропал — обвязка молча ставит заместителя,
договорные тесты модуля (классы клиентов) остаются зелёными, а исполнения модуля в сборке нет вовсе.
"""
from __future__ import annotations

import sys

import pytest

from tests5.kit.core import assembly, contract


def test_every_module_of_the_contract_has_its_build():
    assert contract.MODULES, "перечень модулей службы хоста пуст — проверять нечего"
    assert set(assembly.BUILDS) == set(contract.MODULES), "перечень собранных модулей не совпадает с договором"
    for module, built in assembly.BUILDS.items():
        assert callable(getattr(built, "build", None)), f"у сборки модуля {module} нет build()"


def test_a_module_without_its_build_is_an_assembly_error_not_a_stand_in():
    with pytest.raises(assembly.AssemblyError, match="nosuch"):
        assembly.builds(("fw", "nosuch"))
    assert "awgbot.core.nosuch.build" not in sys.modules, "на месте недостающей сборки оказался заместитель"


def test_the_kit_has_no_stand_in_for_absent_modules():
    for name in ("ABSENT", "PRESENT", "AbsentModule", "present"):
        assert not hasattr(assembly, name), f"в обвязке остался механизм заместителей: {name}"
