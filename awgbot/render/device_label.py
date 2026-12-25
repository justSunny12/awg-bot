"""device_label.py — значок состояния устройства и подпись его кнопки в списках (карточка профиля, устройства).

Значок один, по приоритету: шлюз — «🛰»; закрыто видимой для смотрящего причиной, кроме приостановки, — «⛔»;
закрыто только приостановкой — «⏸️» (это не блокировка: снимется с паузой); код передачи выпущен и не
предъявлен — «⏳»; на связи — «🟢», иначе «🔴». Какие причины видит смотрящий, решает агент — `Closure.reasons`;
«как видит владелец» администратору — `Closure.shown`.

Имя по умолчанию (`title`) — по происхождению устройства, а не по нынешнему месту: пустое имя без закрытого ключа на
сервере — пир, которого сервер не заводил, — «Неизвестный пир <адрес>», где бы он теперь ни лежал (перенесённый из
карантина в профиль пользователя остаётся таким же); пустое имя с ключом — первое устройство администратора, заведённое
с ключом, — «Админ». Признак карантина (`foreign`) для этого не годится: он считается по служебному профилю и снимается
переносом. Слова прежней версии.

Подпись — для кнопки, где разметки нет: «✳️» — у устройства без закрытого ключа на сервере (тот же значок, что в
карточке устройства), имя держателя в скобках у переданного; шлюз — «🛰 Имя [шлюз]» без значка состояния.
"""
from __future__ import annotations

from typing import AbstractSet, Final

from awgbot.proto.types import Moment
from awgbot.render.clock import Clock

PAUSED: Final = "paused"
GATEWAY: Final = "🛰"
GATEWAY_TAG: Final = "[шлюз]"           # метка шлюза вместо значка состояния и держателя
KEYLESS: Final = "✳️"


def title(name: str, *, keyed: bool, address: str) -> str:
    """Имя устройства для показа: своё; пусто — имя по умолчанию по наличию ключа (шапка модуля)."""
    if name:
        return name
    return "Админ" if keyed else f"Неизвестный пир {address}"


def icon(*, gateway: bool, reasons: AbstractSet[str], handover: bool, online: bool) -> str:
    """Значок состояния устройства по приоритету (шапка модуля)."""
    if gateway:
        return GATEWAY
    if reasons - {PAUSED}:
        return "⛔"
    if reasons:
        return "⏸️"
    if handover:
        return "⏳"
    return "🟢" if online else "🔴"


def seen(clock: Clock, *, online: bool, last: Moment | None) -> str:
    """Связь словами богатого экрана: в сети, когда был (живым временем) или ни разу."""
    if online:
        return "в сети"
    return "не подключался" if last is None else f"был в сети {clock.tg_r(last)}"


def label(name: str, state: str, *, gateway: bool, keyless: bool, holder: str = "") -> str:
    """Подпись кнопки устройства: значок, имя, «✳️» без закрытого ключа на сервере, «[держатель]» у переданного."""
    if gateway:
        return f"{GATEWAY} {name} {GATEWAY_TAG}"
    return f"{state} {name}" + (f" {KEYLESS}" if keyless else "") + (f" [{holder}]" if holder else "")


__all__ = ["GATEWAY", "KEYLESS", "PAUSED", "icon", "label", "seen", "title"]
