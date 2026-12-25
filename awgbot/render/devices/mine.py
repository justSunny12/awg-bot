"""mine.py — слова «📱 Мои устройства» администратора: шапка с числом устройств и пределом мест."""
from __future__ import annotations

from typing import Final

from awgbot.render.devices import terms
from awgbot.render.screen import head

TITLE: Final = "📱 Мои устройства"


def header_admin(n: int, limit: int) -> str:
    """«📱 Мои устройства · 2, без лимита» / «· 2 из 5»; ни одного и без предела — заголовок и строка «пока нет»
    (с пределом — «0 из 5»: число мест говорит само)."""
    if not n and not limit:
        return head(TITLE) + "\n\n" + terms.EMPTY
    return head(TITLE, meta=[f"{n} из {limit}" if limit else f"{n}, без лимита"])


__all__ = ["TITLE", "header_admin"]
