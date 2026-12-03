"""model.py — типы договора модуля people: ответы сценариев нескольких модулей области людей.

Своих кодов отказа у модуля нет: сценарий отдаёт отказ шага как есть (`users`: `no_profile`, `service`;
`subscription`: `kind`; `devices`: `no_seat`, `pool_full`, `issued`, …; `traffic`: `over_profile`; `blocks`:
`admin_profile`; `identity`: `admin_exists` — первое устройство из терминала при назначенном администраторе).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final

from awgbot.agent.access.model import DeviceId, ParticipantId, ProfileId
from awgbot.agent.devices.model import Device
from awgbot.agent.devices.model import Removed as DeviceRemoved
from awgbot.agent.identity.model import BindingRef
from awgbot.agent.settings.model import Limits, Setting
from awgbot.agent.users.model import Title
from awgbot.proto.types import Max, Min

PauseDays = Annotated[int, Min(0), Max(3650)]            # приостановка вместе с блокировкой: 0 — без срока


@dataclass(frozen=True)
class Kept:
    """Устройство, которое снять не удалось: номер и имя, каким оно было перед попыткой. Не вся запись
    устройства: после неудавшегося снятия её поля (пара, двойник) могли измениться, и снимок до попытки
    выдал бы прежнее за нынешнее; номер и имя попытка не меняет. В `Removed.kept` — по возрастанию
    номера."""
    device: DeviceId
    name: Title


@dataclass(frozen=True)
class Removed:
    """Исход удаления профиля. `kept` — устройства, которые снять не удалось: пока есть хоть
    одно, профиль остаётся (`done` — нет), — по возрастанию номера устройства; `gone` — снятые."""
    done: bool
    kept: list[Kept]
    gone: list[DeviceRemoved]


@dataclass(frozen=True)
class Bootstrap:
    """Первое устройство администратора: его профиль и устройство в нём. Конфиг выдаёт тот, кто
    позвал (установщик — в терминале, бот — в чате), чтением `configs.of_device(device.id)`."""
    profile: ProfileId
    device: Device


@dataclass(frozen=True)
class Recipient:
    """Участник, до которого доходит слово по набору профилей: владелец (`owns`) и (или)
    держатель устройства одного из них (`holds`)."""
    participant: ParticipantId
    owns: list[ProfileId]
    holds: bool
    bindings: list[BindingRef]


# говорить ли администратору об активированном приглашении (`evt_profile_invite_activated`, раздел «👥 События»):
# ключ читает агент — файл каталога агента, строка исключения раскладки, как у `notifications.email_fallback`
TELL_ACTIVATION: Final = Setting("notifications.client_events.activation", True, Limits("bool"),
                                 "agent/notifications.yaml", settable=True)
SETTINGS: Final = (TELL_ACTIVATION,)

__all__ = ["Bootstrap", "Kept", "PauseDays", "Recipient", "Removed", "SETTINGS", "TELL_ACTIVATION"]
