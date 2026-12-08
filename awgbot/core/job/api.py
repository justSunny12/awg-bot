"""api.py — договор модуля job: итоги заданий службы хоста.

Работа дольше класса «скрипт» идёт заданием: операция владельца ставит его и отвечает
номером (`Started`), исход читается здесь. Ожидание итога — одна техника клиента
службы хоста в ядре агента (`agent/kernel/host/job.py::wait`) над `wait`; срок ожидания
называет вызывающий по константе договора модуля-владельца (`*_S`).

Классы: `wait` — `agent`, `open`; `running` — `agent`, `cli`.
"""
from __future__ import annotations

from typing import Annotated, Final, Protocol

from awgbot.core.job.model import WAIT_MAX, Job, JobId
from awgbot.proto.ops import read
from awgbot.proto.types import Max, Min


class Api(Protocol):
    @read(time="apply")
    def wait(self, id: JobId, seconds: Annotated[int, Min(0), Max(WAIT_MAX)]) -> Job:
        """Исход задания: готов — сразу; нет — ждать до `seconds`, затем ответ «идёт»
        (`ran` нет). Задания с таким номером нет или исход старше `KEEP_S` —
        `invalid{why: unknown, path: id}`. После перезапуска службы хоста прежние номера
        неизвестны (тот же отказ): штатная остановка задания дожидается, при сбое процесса
        работа могла оборваться — итог не узнан, судит факт ресурса, а не этот отказ."""

    @read
    def running(self) -> tuple[Job, ...]:
        """Задания, которые идут сейчас (у всех `ran` нет)."""


# Роли хоста, которым открыта каждая операция: операция есть у роли, чей агент её зовёт, а чтения
# терминала и операции без вызывающего — у роли, чей это ресурс. Служба хоста другой роли операции
# не регистрирует (`unknown_op`): агент шлюза не поставит таблицу файервола сервера и не заведёт
# интерфейс сервера, даже если его код или разводка ошиблись.
_BOTH: Final = frozenset({"running", "wait"})
SERVED: Final = {"server": _BOTH,
                 "gateway": _BOTH}
