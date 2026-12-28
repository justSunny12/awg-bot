"""create.py — слова мастера нового профиля: данные ответы таблицей и под ними вопрос — имя, лимит устройств, лимит трафика,
срок подписки.

Строки — из простых значений: имя, предел мест, предел трафика в ГБ (0 — без предела; `None` — ещё не отвечено). Подписи
сроков и отказ «вида нет» — `kinds`, переспросы чисел — `terms`: они общие с продлением и правкой.
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from awgbot.render.clock import INFINITY
from awgbot.render.profiles import terms
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e
from awgbot.render.textfmt.fit import Step

NEW: Final = "Новый профиль"
NAME: Final = "👤 Имя"                  # строка черновика; прочие — строки карточки (`terms`)
# кнопка срока из мастера, данных которого уже нет (бот перезапускался, кнопка старого мастера)
STALE_DIALOG: Final = "Диалог устарел — открой создание профиля заново"


def _traffic(gb: int) -> str:
    return f"{gb} ГБ в месяц" if gb else INFINITY


def draft(steps: Sequence[Step], name: str | None, devices: int | None, gb: int | None,
          to_name: str, to_devices: str, to_traffic: str) -> str:
    """Черновик: только данные ответы, у каждого — слово-кнопка."""
    facts = []
    if name is not None:
        facts.append((NAME, f"{_e(name)} · {to_name}"))
    if devices is not None:
        facts.append((terms.SEATS, f"{terms.devices(devices) if devices else INFINITY} · {to_devices}"))
    if gb is not None:
        facts.append((terms.TRAFFIC, f"{_traffic(gb)} · {to_traffic}"))
    return rich.path(*steps) + rich.facts(facts)


def ask_name() -> tuple[str, ...]:
    return rich.para("✏️ <b>Имя профиля</b>"), rich.para("Как назвать? Пришли имя профиля сообщением, например: «Ксюша»")


def pick_devices() -> tuple[str, ...]:
    return (rich.para("📱 <b>Лимит устройств</b>"),)


def ask_devices() -> tuple[str, ...]:
    """«✏️ Другое» у устройств."""
    return rich.para("✏️ <b>Лимит устройств</b>"), rich.para("Пришли число; 0 — без лимита")


def pick_traffic() -> tuple[str, ...]:
    return rich.para("📊 <b>Лимит трафика</b>, ГБ в месяц"), rich.para("Общий на все устройства профиля")


def ask_traffic() -> tuple[str, ...]:
    """«✏️ Другое» у трафика."""
    return rich.para("✏️ <b>Лимит трафика</b>, ГБ в месяц"), rich.para("Пришли число ГБ; 0 — без лимита")


def pick_term() -> tuple[str, ...]:
    return rich.para("💳 <b>Срок подписки</b>"), rich.para("Выберешь — сразу создам профиль и пришлю приглашение")


__all__ = ["NAME", "NEW", "STALE_DIALOG", "ask_devices", "ask_name", "ask_traffic", "draft", "pick_devices",
           "pick_term", "pick_traffic"]
