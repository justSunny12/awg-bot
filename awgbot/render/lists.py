"""lists.py — слова экранов-списков и экрана «весь список»: метка страницы.

Бот разбивает список на страницы сам; здесь только то, что человек видит о странице.
"""
from __future__ import annotations


def page_label(cur: int, total: int) -> str:
    """«стр. 2 из 3» в шапке — только когда страниц больше одной; cur — с нуля."""
    return f"стр. {cur + 1} из {total}" if total > 1 else ""


__all__ = ["page_label"]
