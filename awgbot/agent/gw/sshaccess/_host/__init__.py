"""_host — сторона хоста модуля gw.sshaccess: sshd шлюза (`host.*`), файл `firewall.env` и наборы с динамикой
таблицы обвязки (`fw.gw_local`, `fw.gw_local_put`, `fw.gw_set_put`), вторые владельцы правил (`host.fw_rivals`).
Подсети локальной сети внешнего интерфейса модуль берёт у `gw.host` (`Plumbing.lan_nets`, `lan_nets6`) — своих
чтений маршрутов нет.

Чтения отвечают, что на хосте по факту; отказ службы хоста — `kernel.host.HostRefused` как есть: «не узнать» —
не «sshd не запущен», не «владельца нет», не «подсети нет». Смена порта sshd — задание службы хоста
(`host.sshd_port_put` → ожидание итога → `host.port_put_result`); запуск и ожидание разделены: запускает действие,
ждёт такт `gw.sshaccess.change`. Исполнение — `core.Core` над клиентом службы хоста.
"""
from __future__ import annotations

from typing import Protocol, Sequence

from awgbot.core.fw.model import GwDynSet, GwLocal
from awgbot.core.host.model import PortHolder, PortPut, Rivals, SshdOwner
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

    def omv_rules(self) -> int:
        """Сколько правил файервола задано в OMV."""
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

    def rivals(self) -> Rivals:
        """Вторые владельцы правил файервола."""
        ...

    def local(self) -> GwLocal:
        """`firewall.env` как записан (ключа нет — поле `None`)."""
        ...

    def local_put(self, patch: GwLocal) -> bool:
        """Записать названные поля `firewall.env`; ответ — менялся ли файл."""
        ...

    def set_put(self, name: GwDynSet, elems: Sequence[str]) -> bool:
        """Набор с динамикой таблицы обвязки — состав целиком; ответ — менялось ли в ядре."""
        ...


__all__ = ["Host"]
