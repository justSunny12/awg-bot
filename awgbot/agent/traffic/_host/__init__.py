"""_host — сторона хоста модуля traffic: таблица учёта трафика через шлюзы.

Таблицу `inet awg_bot_acct` читает и ставит служба хоста (`fw.acct_get`, `fw.acct_put`); текст таблицы
рендерит она же из состава, названного здесь. Показания только читаются, никогда не сбрасываются.
Пиры ядра и номер загрузки хоста — не своя сторона: `peers.show`, `health.boot`. Отказ службы хоста —
`kernel.host.HostRefused` как есть: «не узнать» — не «нет», тело решает, что из этого следует.
Исполнение — `core.Core` над клиентом службы хоста.
"""
from __future__ import annotations

from typing import Protocol

from awgbot.core.fw.model import AcctDevices, AcctImage, AcctLinks, AcctSubnets


class Host(Protocol):
    def acct_get(self) -> AcctImage | None:
        """Таблица учёта со слов ядра: поколение, показания, карты (`fw.acct_get`); `None` — таблицы
        нет; не прочиталась — отказ."""
        ...

    def acct_put(self, links: AcctLinks, subnets: AcctSubnets, devices: AcctDevices) -> bool:
        """Состав учёта (`fw.acct_put`); `False` — писать было нечего."""
        ...


__all__ = ["Host"]
