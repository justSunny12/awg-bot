"""api.py — договор модуля sshaccess: порт входа на сервере.

Порт живёт в двух местах — в настройках (его держит фильтр) и в sshd; меняются
оба. Порядок: сначала настройка — таблица открывает новый порт, затем sshd;
sshd не принял — настройка возвращается. Конфигом sshd владеет другая
программа — менять отсюда нельзя: она вернёт порт при первой своей генерации.
"""
from __future__ import annotations

from typing import Protocol

from awgbot.agent.sshaccess.model import PortFact, SshdOwner, SshNote
from awgbot.proto.ops import act, read
from awgbot.proto.types import Port


class Api(Protocol):
    @read
    def port(self) -> PortFact:
        """Порт в настройках и порт, на котором слушает sshd."""

    @read
    def owner(self) -> SshdOwner:
        """Кто владеет конфигом sshd. Служба хоста не ответила — `unavailable`:
        «не узнать» — не «владельца нет»."""

    @read
    def port_busy(self, port: Port) -> str:
        """Кто слушает порт: имя процесса («?» — сокет есть, имя не видно);
        пусто — свободен. Свой нынешний порт — тоже занят."""

    @act
    def port_change(self, port: Port) -> Port:
        """Перевести sshd и фильтр на порт; ответ — прежний порт. Отказы:
        `failed{why: foreign_owner}`, `failed{why: same}`, `failed{why: busy}`,
        `failed{why: sshd}`."""

    @act
    def tick(self) -> list[SshNote]:
        """Такт: расхождение порта (у конфига есть владелец — настройка следует
        за ним; нет — предупреждение) и «вход открыт всем». Каждое — раз на
        значение; расхождения нет — отметка снимается."""
