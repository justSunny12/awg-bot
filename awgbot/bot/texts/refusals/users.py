"""users.py — слова отказов модуля профилей: новое приглашение, создание и удаление профиля.

Те же, что говорил прежний слой, перевыпуская приглашение (профиля нет, приглашение уже
предъявлено) и заводя профиль (вида периода нет в настройках): бот, перешедший на агента, говорит
администратору то же самое. Удаление профиля администратора агент отказывает кодом — словами, которыми
бот отказывал сам, проверив профиль заранее.
"""
from __future__ import annotations

from typing import Callable, Final, Mapping, Union

ADMIN_UNDELETABLE: Final = "Профиль администратора нельзя удалить"


def unknown_period(kind: object) -> str:
    """Вида периода нет в настройках установки — с его именем, как у прежней обёртки."""
    return f"Неизвестный период: {kind}"


WORDS: Final[Mapping[tuple[str, str], Union[str, Callable[[Mapping[str, object]], str]]]] = {
    ("users.invite", "no_profile"): "Пользователь не найден",
    ("users.invite", "active"): "Пользователь уже активирован — инвайт не нужен",
    ("users.create", "kind"): lambda d: unknown_period(d.get("kind", "")),
    ("users.remove", "service"): ADMIN_UNDELETABLE,
}

__all__ = ["ADMIN_UNDELETABLE", "WORDS", "unknown_period"]
