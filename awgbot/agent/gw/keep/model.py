"""model.py — типы договора gw.keep: копия настроек шлюза на сервере AWG (своих резервных копий у шлюза нет).

Блок (`wire.gwchan.keep.Items`): настройки с признаком `keep` (`settings.kept()` — перечень объявлениями
владельцев), правила SSH-доступа (`gw.sshaccess.saved()`), ящик почты с памяткой «оставить своё»
(`notify.mail.secret()`, `gw.cfg.declined("mail")`) и счёт месяца линка. Своё не шлётся, пока сервер в этой сессии не
ответил на `hello`; блок того же устройства на чистой установке (блок ни разу не уходил, человек не правил ни одного
ключа) применяется молча, иначе — вопросом. Сбой применения ничего не теряет: записанное откатывается, своё не уходит.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

from awgbot.proto.types import Moment

Why = Literal["restore", "device", "same"]       # блок: из резервной копии сервера / прежнего устройства / этой машины


@dataclass(frozen=True)
class Kept:
    """Синхронизация копии: уходил ли блок хоть раз, подтверждён ли сервером нынешний, когда уходил счёт линка, ждёт
    ли файервол из копии перевыставления обвязки."""
    synced: bool
    acked: bool
    sent_at: Moment | None
    fw_pending: bool


# причина `evt_backup_gateway_settings_not_returned.reason`:
# настройка не записалась или не прошла объявление / правило SSH-доступа не прошло проверку или не записалось / ящик
# не записался; текст системы — полем `os`
NotReturned = Literal["settings", "ssh", "mail"]

TRAFFIC_EVERY_S: Final = 6 * 3600                # счёт линка серверу — не чаще, с разбросом 0,6…1,4
SETTINGS: Final = ()

__all__ = ["Kept", "NotReturned", "SETTINGS", "TRAFFIC_EVERY_S", "Why"]
