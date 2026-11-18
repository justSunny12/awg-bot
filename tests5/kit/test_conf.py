"""Самопроверка настроек модуля из словаря теста.

Цена ошибки: опечатка в ключе теста тихо оставляет умолчание — тест проверяет не то значение, что
думает автор; модуль, читающий чужую или секретную настройку через `Conf`, проходит тест и
нарушает границу владения.
"""
from __future__ import annotations

from dataclasses import dataclass

import pytest

from tests5.kit import DictConf


@dataclass(frozen=True)
class _Limits:
    kind: str


@dataclass(frozen=True)
class Decl:
    """Объявление глазами ядра (утиная форма `kernel.conf.Declared`)."""
    key: str
    default: object
    limits: _Limits = _Limits("int")
    file: str = "agent/health.yaml"
    hot: bool = True
    secret: bool = False


HOUR = Decl("app.health.hour", 4)
STEP = Decl("app.health.step", 60)
TOKEN = Decl("app.health.token", "", _Limits("str"), "agent/secrets.env", secret=True)
ALIEN = Decl("app.peers.alive", 30)


def test_the_value_is_the_tests_or_the_declared_default():
    conf = DictConf((HOUR, STEP), {"app.health.hour": 7})
    assert conf.get(HOUR) == 7 and conf.get(STEP) == 60, "умолчание объявления не действует"


def test_a_key_the_module_did_not_declare_is_a_mistake_of_the_test():
    with pytest.raises(AssertionError, match="не объявлена"):
        DictConf((HOUR,), {"app.health.houre": 7})


def test_the_module_reads_and_writes_only_its_own_non_secret_settings():
    conf = DictConf((HOUR, TOKEN))
    with pytest.raises(AssertionError, match="не объявлена"):
        conf.get(ALIEN)
    with pytest.raises(AssertionError, match="секрет"):
        conf.get(TOKEN)
    with pytest.raises(AssertionError, match="секрет"):
        DictConf((TOKEN,), {"app.health.token": "DUMMY"})


def test_the_owners_write_is_in_force_at_once_and_recorded():
    conf = DictConf((HOUR,))
    conf.put(HOUR, 9)
    assert conf.get(HOUR) == 9 and conf.puts == [("app.health.hour", 9)]


def test_a_change_past_the_module_is_told_to_the_scheduler():
    told: list = []
    conf = DictConf((HOUR,))
    conf.on_change = told.append
    conf.change("app.health.hour", 2)
    assert conf.get(HOUR) == 2 and told == [("app.health.hour",)], "правка мимо модуля не дошла до планировщика"
    conf.put(HOUR, 3)
    assert told == [("app.health.hour",)], "своя запись владельца сочтена правкой мимо модуля"
