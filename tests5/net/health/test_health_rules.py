"""Правила операций `health` и перечень того, что исполняет каждая роль.

Цена ошибки: замер ресурсов, открытый пользователю, показывает чужому человеку загрузку сервера; «🔄 Обновить»,
закрытый терминалу шлюза, оставляет администратора шлюза без бота без замера; `memory` на шлюзе (там гостевой
зоны нет) или `hardware` на сервере регистрируют на проводе операции, которых роль не исполняет.
"""
from __future__ import annotations

from awgbot.agent.access.model import ADMINS, ON_HOST
from awgbot.agent.health import api as health_api
from tests5.net._rules import Want, problems

WANT = {
    "boot": Want("read"),
    "resources": Want("read", ADMINS),
    "measure": Want("act", ADMINS, ON_HOST),
    "memory": Want("read"),
    "awg_module": Want("read"),
    "hardware": Want("read"),
    "alert_streak": Want("read"),
}


def test_every_operation_has_the_rule_named_by_the_contract():
    assert problems("health", health_api.Api, WANT) == []


def test_each_role_serves_exactly_its_operations():
    """Шлюзу — всё, кроме доступной памяти; серверу — без железа и длины серии; гостю — загрузка и замер."""
    every = frozenset(WANT)
    assert health_api.SERVED == {
        "server": every - {"hardware", "alert_streak"},
        "gateway": every - {"memory"},
        "guest": frozenset({"boot", "resources", "measure"}),
    }
