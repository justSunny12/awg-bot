"""
routing_doctor.py — послойная проверка тракта условной маршрутизации: команда
терминала (`awg-bot routing-doctor`) над телом модуля маршрутизации агента
(`agent/routing/doctor.py`).

Здесь — прежние имена и сборка портов: фасады хоста и настройки установки
берутся при каждом вызове (подмены в тестах — на фасадах и в `config`).
"""
from __future__ import annotations

import sys

from awgbot.agent.routing import doctor
from awgbot.agent.routing.doctor import _BAD, _OK, _STALE_HANDSHAKE, _WARN  # noqa: F401  — прежние имена
from awgbot.common import config, settings


def _ports() -> doctor.Ports:
    from awgbot.bot.texts.fmt import plural_ru
    from awgbot.infra import rfacct, routing
    from awgbot.util.textfmt.base import NBSP_THIN
    return doctor.Ports(routing=routing, acct=rfacct, gw_interface=config.ROUTING_GW_INTERFACE,
                        table=config.ROUTING_TABLE, user_prefix=config.ROUTING_SET_USER_PREFIX,
                        poll_minutes=lambda: settings.get_int("app.scheduler.traffic_poll_minutes", 5),
                        plural=plural_ru, thin=NBSP_THIN)


def _line(mark: str, title: str, detail: str = "") -> None:
    print(f"[{mark}] {title}" + (f"\n         {detail}" if detail else ""))


def _probe_layers() -> list[tuple[str, str, str]]:
    """Слои снизу вверх. Возвращает (метка, заголовок, подробность)."""
    return doctor.probe_layers(_ports())


def _mb(n: int) -> str:
    from awgbot.util.textfmt.base import NBSP_THIN
    return doctor.mb(n, NBSP_THIN)


def _probe_rf_acct(pause: float = 3.0) -> list[tuple[str, str, str]]:
    """Слой учёта: два чтения с паузой — растёт ли итог прямо сейчас."""
    return doctor.probe_rf_acct(_ports(), pause)


def main() -> int:
    return doctor.run(_ports(), _line, print)


if __name__ == "__main__":
    sys.exit(main())
