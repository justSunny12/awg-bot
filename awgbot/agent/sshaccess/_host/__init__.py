"""_host — сторона хоста модуля sshaccess: sshd хоста у службы хоста (`host.*`).

Чтения отвечают, что на хосте по факту: кто слушает порт, какие порты слушает sshd, кто владеет его
конфигом. Смена порта — задание службы хоста (`host.sshd_port_put` → ожидание итога → данные итога
`host.port_put_result`): проверки до перезапуска и откат файлов, если sshd новый конфиг не принял. Запуск и
ожидание разделены: запускает действие, ждёт такт. Отказ службы хоста — `kernel.host.HostRefused` как есть:
«не узнать» — не «никто не слушает» и не «владельца нет». Исполнение — `core.Core` над клиентом службы хоста
(сервер; на шлюзе те же операции зовёт сторона `gw.sshaccess`).
"""
from __future__ import annotations

from typing import Protocol, Sequence

from awgbot.core.host.model import PortHolder, PortPut, SshdOwner
from awgbot.core.job.model import JobHow
from awgbot.core.model import Ran


class Host(Protocol):
    def listening(self) -> Sequence[int]:
        """Порты, которые sshd слушает сейчас, по возрастанию; пусто — sshd не запущен."""
        ...

    def owner(self) -> SshdOwner:
        """Владелец конфига sshd."""
        ...

    def effective(self) -> Sequence[int]:
        """Порты, которые sshd применил бы по конфигу (`sshd -T`), в его порядке."""
        ...

    def port_busy(self, port: int) -> PortHolder | None:
        """Кто слушает порт; `None` — свободен."""
        ...

    def port_start(self, port: int) -> str:
        """Запустить задание перевода sshd на порт (`host.sshd_port_put`); ответ — номер задания."""
        ...

    def port_wait(self, job: str) -> tuple[Ran[JobHow], PortPut | None]:
        """Дождаться итога задания (до `PORT_PUT_S` с запасом); данные итога — когда задание не удалось (`None` —
        их не прочитать). Номер службе хоста неизвестен — `invalid{why: unknown}` как есть."""
        ...

    def changing(self) -> bool:
        """Идёт ли задание смены порта (`job.running` называет вид `sshdport`)."""
        ...


__all__ = ["Host"]
