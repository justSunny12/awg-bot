"""api.py — договор модуля link: обвязка шлюза скриптом поставки под core."""
from __future__ import annotations

from typing import Annotated, Protocol

from awgbot.core.link.model import ENV_LINES, Conf, EnvLine, Script
from awgbot.core.unit.model import UNIT_LINES, UnitEnvLine
from awgbot.proto.ops import act
from awgbot.proto.types import IfName, Max, Min, Net4, Port


class Api(Protocol):
    @act(time="script")
    def gw_link_apply(self, conf: Conf, iface_nets: Annotated[tuple[Net4, ...], Max(16)],
                      extra: Annotated[tuple[EnvLine, ...], Max(ENV_LINES)]) -> Script:
        """Конфиг линка шлюза — скриптом обвязки `--link-apply`: core собирает
        файл из строк по белому списку (ключ вне списка — `invalid`), окружение
        — из строк юнита обвязки (`extra` — сверх них: при сопряжении юнита ещё
        нет), скрипт сам сверяет конфиг вторым рубежом и ставит его (`syncconf`
        или down/up). В ответе — итог `link: unchanged|syncconf|restarted`."""

    @act(time="script")
    def gw_uplink_begin(self, conf: Conf, uplink_if: IfName,
                        keys: Annotated[tuple[UnitEnvLine, ...], Max(UNIT_LINES)],
                        wait: Annotated[int, Min(0), Max(300)]) -> Script:
        """Начать транзакцию аплинка: взять замок обвязки (ждать до `wait` с;
        занято — `busy`), записать ключи признания в юнит обвязки, поставить
        конфиг аплинка скриптом `--uplink` (копия прежнего остаётся у скрипта,
        юнит аплинка поднят). Замок остаётся у core до `gw_uplink_end` или до
        предельного срока удержания. Итог `uplink: unchanged|installed|refused`."""

    @act(time="script")
    def gw_uplink_end(self, uplink_if: IfName, commit: bool) -> Script:
        """Закончить транзакцию: `--uplink-commit` (копию прежнего прочь) или
        `--uplink-revert` (прежний назад и подъём); замок отпускается в любом
        исходе. Без начатой транзакции (перезапуск посреди неё) — шаг под
        коротким замком: откат по журналу агента; занято — `busy`."""

    @act(time="script")
    def gw_join(self, conf: Conf, channel_port: Port | None) -> Script:
        """Линк по токену с карантином (`--join`) при подключении шлюза командой."""

    @act(time="script")
    def gw_join_finish(self, channel_port: Port | None,
                       env: Annotated[tuple[EnvLine, ...], Max(ENV_LINES)]) -> Script:
        """Полная обвязка после сопряжения (`--apply` стоящего конфига линка):
        юнита ещё нет — подсеть пользователей, соседи и резолвер — в `env`."""
