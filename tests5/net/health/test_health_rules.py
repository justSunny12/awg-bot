"""Правила операций `health` и перечень того, что исполняет каждая роль.

Цена ошибки: замер ресурсов, открытый пользователю, показывает чужому человеку загрузку сервера; «🔄 Обновить»,
закрытый терминалу шлюза, оставляет администратора шлюза с неработающим ботом без замера; `memory` на шлюзе
или `hardware` на сервере регистрируют на проводе операции, которых роль не исполняет.
"""
from __future__ import annotations

from awgbot.agent.access.model import ADMINS, ON_HOST
from awgbot.agent.health import api as health_api
from tests5.net._rules import Want, problems

WANT = {
    "boot": Want("read"),
    "resources": Want("read", ADMINS),
    "measure": Want("act", ADMINS, ON_HOST),
    "awg_module": Want("read", ADMINS),
    "hardware": Want("read"),
    "alert_streak": Want("read"),
    "alerts_on": Want("read"),
    "taken": Want("read"),
    "observed": Want("act"),
    "remarks_mute": Want("act", ADMINS, ON_HOST),
}


def test_every_operation_has_the_rule_named_by_the_contract():
    assert problems("health", health_api.Api, WANT) == []


def test_each_role_serves_exactly_its_operations():
    """Шлюзу — всё; серверу — без железа, длины серии и замера по частям (их зовёт монитор шлюза)."""
    every = frozenset(WANT)
    assert health_api.SERVED == {
        "server": every - {"hardware", "alert_streak", "alerts_on", "taken", "observed"},
        "gateway": every,
    }
