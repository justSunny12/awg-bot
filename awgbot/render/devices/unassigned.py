"""unassigned.py — слова «📦 Без профиля»: шапка с числом устройств, которые добавлены не ботом, и подпись кнопки
устройства «✳️ имя · адрес».

Подпись — своя, не общая подпись кнопки устройства: здесь нет значка состояния, зато есть адрес — по нему
администратор узнаёт чужой пир. «✳️» — у устройства без закрытого ключа на сервере, имя без имени — словами по
умолчанию (`device_label.title`).
"""
from __future__ import annotations

from typing import Final

from awgbot.render import device_label
from awgbot.render.screen import head

TITLE: Final = "📦 Без профиля"
NOBODY: Final = "никого"


def header(n: int) -> str:
    """«📦 Без профиля: 1 — устройство добавлено не ботом»; пусто — «никого»."""
    if not n:
        return head(TITLE, value=NOBODY)
    return head(TITLE, value=f"{n} — {'устройство добавлено' if n == 1 else 'устройства добавлены'} не ботом")


def entry(name: str, address: str, *, keyed: bool) -> str:
    """Подпись кнопки устройства в списке."""
    shown = device_label.title(name, keyed=keyed, address=address)
    return ("" if keyed else f"{device_label.KEYLESS} ") + f"{shown} · {address}"


__all__ = ["NOBODY", "TITLE", "entry", "header"]
