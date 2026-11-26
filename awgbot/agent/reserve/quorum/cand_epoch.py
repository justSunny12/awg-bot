"""cand_epoch.py — общее двух сторон кандидата вокруг решения «забираю»: эпоха своего голосующего и «диск до слова».

Эпоха своего голосующего о линии счёта держится сверками стороны: не ниже известной эпохи линии; поднята, пока решение
исполняется; назад к факту, когда решения в строке не осталось — обязательства шлюзов пишутся и снимаются только
вместе с ним. Что значит «исполняется» и откуда известная эпоха линии, решает сторона: сюда они приходят готовыми.
Отметка «поднимал» — память процесса.

Слово, которое обещает записанное, не обгоняет диск: запись строки сначала зафиксирована, затем на диске, затем слово.
Диск отказал — слова нет, отметка остаётся: следующий повод пробует снова.

Замка здесь нет: зовёт сторона под своим замком входов. Входы своего голосующего берут замок входов голосующих —
из-под замка держателя машины и из транзакции их не зовут.
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.kernel.db import Kernel
from awgbot.agent.reserve.quorum.cand_needs import OwnEpochs
from awgbot.proto.types import IfName

log = logging.getLogger("awgbot.agent.reserve")


class OwnEpoch:
    def __init__(self, own: OwnEpochs) -> None:
        self._own: Final = own
        self._raised = False                     # своего голосующего поднимало своё «забираю»

    def settle(self, name: IfName, epoch: int | None, known: int, taking_e: int | None, running: bool) -> None:
        """Сверка: `epoch` — эпоха голосующего на интерфейсе `name` (нет его — `None`), `known` — известная эпоха
        линии по фактам, `taking_e` — эпоха решения в строке (нет его — `None`), `running` — решение исполняется."""
        # поднятая своим «забираю» эпоха, сравнявшаяся с известной, — уже факт: иначе откат ниже увёл бы под неё
        if epoch is not None and (epoch < known or (self._raised and epoch == known)):
            self._own.epoch_in(name, known)
        if taking_e is not None and running and not self._raised:
            # процесс перезапущен посреди исполнения; голосующего ещё нет — повторит следующая сверка
            self._raised = bool(self._own.raise_to(name, taking_e + 1))
        if taking_e is None and self._raised:
            self._own.rollback(name)
            self._raised = False

    def lift(self, name: IfName, e: int) -> None:
        """Решение под эпохой `e` на диске: свой голосующий — выше неё."""
        if self._own.raise_to(name, e + 1):
            self._raised = True

    def forget(self) -> None:
        self._raised = False


class DiskFirst:
    def __init__(self, kernel: Kernel, code: str) -> None:
        self._kernel: Final = kernel
        self._code: Final = code                 # код строки журнала об отказе диска — первым аргументом записи
        self._unsynced = False                   # запись строки зафиксирована, но ещё не на диске

    def written(self) -> None:
        """Запись строки, которую ждёт слово, зафиксирована: до диска слова нет."""
        self._unsynced = True

    def flush(self) -> bool:
        """Записанное — на диск. Не вышло — слова нет, отметка остаётся: следующий повод пробует снова."""
        if not self._unsynced:
            return True
        try:
            self._kernel.to_disk()
        except Exception as e:                       # noqa: BLE001 — отказ диска оборота не роняет
            log.warning("%s err=%s", self._code, type(e).__name__)
            return False
        self._unsynced = False
        return True

    def forget(self) -> None:
        self._unsynced = False


__all__ = ["DiskFirst", "OwnEpoch"]
