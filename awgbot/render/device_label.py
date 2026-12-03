"""device_label.py — значок состояния устройства и подпись его кнопки в списках (карточка профиля, устройства).

Значок один, по приоритету: шлюз — «🛰»; закрыто видимой для смотрящего причиной, кроме приостановки, — «⛔»;
закрыто только приостановкой — «⏸️» (это не блокировка: снимется с паузой); код передачи выпущен и не
предъявлен — «⏳»; на связи — «🟢», иначе «🔴». Какие причины видит смотрящий, решает вызывающий: администратору —
все, пользователю и держателю — показанные агентом (`Closure.shown`).

Имя по умолчанию (`title`): у устройства без имени — пир, которого сервер не заводил, — «Неизвестный пир <адрес>»,
иначе (первое устройство администратора, заведённое ботом) — «Админ»; слова прежней версии.

Подпись — для кнопки, где разметки нет: «✳️» — у устройства без закрытого ключа на сервере (тот же значок, что в
карточке устройства), имя держателя в скобках у переданного; шлюз — «🛰 Имя [шлюз]» без значка состояния.
"""
from __future__ import annotations

from typing import AbstractSet, Final

PAUSED: Final = "paused"
GATEWAY: Final = "🛰"
KEYLESS: Final = "✳️"


def title(name: str, *, foreign: bool, address: str) -> str:
    """Имя устройства для показа: своё; пусто — имя по умолчанию (шапка модуля)."""
    if name:
        return name
    return f"Неизвестный пир {address}" if foreign else "Админ"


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


def label(name: str, state: str, *, gateway: bool, keyless: bool, holder: str = "") -> str:
    """Подпись кнопки устройства: значок, имя, «✳️» без закрытого ключа на сервере, «[держатель]» у переданного."""
    if gateway:
        return f"{GATEWAY} {name} [шлюз]"
    return f"{state} {name}" + (f" {KEYLESS}" if keyless else "") + (f" [{holder}]" if holder else "")


__all__ = ["GATEWAY", "KEYLESS", "PAUSED", "icon", "label", "title"]
