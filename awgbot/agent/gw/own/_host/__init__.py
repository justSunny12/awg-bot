"""_host — сторона хоста модуля gw.own: помощник своих списков у службы хоста (`lan.domain_edit` → ожидание
задания → `lan.domain_result`, `lan.domain_list`, `lan.domain_sync`, `lan.domain_fill`, `lan.domain_print`) и
счётчики своих списков по файлам резолвера с признаком «помощник умеет полный список» (`lan.lists_state`).

Отказ службы хоста — `kernel.host.HostRefused` как есть: помощник не ответил — не «список пуст». Исполнение —
`core.Core` над клиентом службы хоста.
"""
from __future__ import annotations

from typing import Protocol, Sequence

from awgbot.core.job.model import JobHow
from awgbot.core.lan.model import DomainCmd, DomainEdit, ListsState, OwnFiles, OwnLists
from awgbot.core.model import Ran


class Host(Protocol):
    def edit(self, cmd: DomainCmd, domains: Sequence[str]) -> tuple[Ran[JobHow], DomainEdit | None]:
        """Правка заданием и итог; построчный итог — когда задание удалось (`None` — не удалось или не прочитан)."""
        ...

    def items(self) -> OwnLists:
        """Свои списки целиком со слов помощника."""
        ...

    def sync(self, vpn: Sequence[str], ru: Sequence[str]) -> Ran[JobHow]:
        """Полный список своих доменов заданием и его исход."""
        ...

    def fill(self, domains: Sequence[str]) -> Ran[JobHow]:
        """Адреса доменов «в туннель» — в набор заданием и его исход."""
        ...

    def files(self) -> OwnFiles:
        """Отпечаток обоих файлов своих списков и есть ли каждый файл."""
        ...

    def counts(self) -> ListsState:
        """Счётчики своих списков по файлам резолвера и признак полного списка у помощника."""
        ...


__all__ = ["Host"]
