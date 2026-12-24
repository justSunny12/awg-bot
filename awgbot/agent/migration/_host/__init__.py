"""_host — сторона хоста модуля migration: поколение AmneziaWG хоста, перезапуск службы агента, уборка сборок
ядра прежнего поколения, идущее задание подъёма интерфейса (сверка начатой подготовки), адреса интерфейсов хоста
(занятое для подсети второго интерфейса).

Файл состояния поколения (`/etc/awg-bot/awg.state`) — файл хоста: его пишут установщик, подготовка (цель) и финал
переезда (поколение основного интерфейса), агент сам его не трогает — читает и пишет операциями службы хоста (`host.awg_gen`, `host.awg_gen_put`). Интерфейсы и
пиры на хосте — не своя сторона: операции `peers`. Отказ службы хоста — `kernel.host.HostRefused` как есть:
«не узнать» — не «нет», тело решает, что из этого следует. Исполнение — `core.Core` над клиентом службы хоста
(одно на все роли).
"""
from __future__ import annotations

from typing import Protocol

from awgbot.core.host.model import AwgGen, PruneHow
from awgbot.core.iface.model import LinkAddrs
from awgbot.core.model import Ran


class Host(Protocol):
    def awg_gen(self) -> AwgGen:
        """Поколение основного интерфейса и цель идущего переезда (`host.awg_gen`); файл не прочитан — отказ."""
        ...

    def awg_gen_put(self, applied: int, target: int | None) -> bool:
        """Записать поколение и цель переезда целиком (`host.awg_gen_put`); `False` — то же уже записано."""
        ...

    def restart(self) -> None:
        """Перезапустить службу агента (`unit.restart("awg-agent.service")`): ответ — до остановки."""
        ...

    def awg_prune(self) -> Ran[PruneHow]:
        """Убрать сборки модуля ядра прежних тегов (`host.awg_prune`)."""
        ...

    def defining(self) -> bool:
        """Идёт задание подъёма интерфейса (`job.running`, вид `ifdefine`): оно переживает перезапуск агента."""
        ...

    def addrs(self) -> tuple[LinkAddrs, ...]:
        """Все интерфейсы хоста с адресами IPv4 со слов ядра (`iface.addrs_all`); не прочитаны — отказ."""
        ...


__all__ = ["Host"]
