"""model.py — типы договора модуля peers."""
from __future__ import annotations

from dataclasses import dataclass

from awgbot.agent.access.model import DeviceId
from awgbot.agent.devices.model import Removed
from awgbot.proto.types import Addr4, IfName


@dataclass(frozen=True)
class Unknown:
    """Пир, которого сервер не заводил: поставлен на служебный профиль."""
    device: DeviceId
    address: Addr4
    iface: IfName


@dataclass(frozen=True)
class Swept:
    """Исход сверки пиров. `gone` — устройства, чей пир пропал и запись убрана;
    `unknown` — пиры, заведённые не сервером; `unread` — интерфейсы, конфиг
    которых не прочитан (о них сверка ничего не решала)."""
    gone: list[Removed]
    unknown: list[Unknown]
    unread: list[IfName]
