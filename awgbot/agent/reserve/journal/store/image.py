"""image.py — образ строки события текстом JSON: одно правило на запись, чтение и сравнение.

Ключ строки — канонически (ключи по порядку): триггеры пишут его в порядке колонок, а ключ сравнивают и хранят в
`jrn_moments` — одинаковый ключ обязан дать одинаковый текст. Значения колонок — в порядке образа.
"""
from __future__ import annotations

import json


def key_image(k: dict[str, object]) -> str:
    return json.dumps(k, ensure_ascii=False, sort_keys=True)


def cols_image(c: dict[str, object] | None) -> str | None:
    return None if c is None else json.dumps(c, ensure_ascii=False)


def parse(img: str | None) -> dict[str, object] | None:
    """Образ → словарь; пусто — `None`; не объект JSON — `ValueError`."""
    if img is None or img == "":
        return None
    got = json.loads(img)
    if not isinstance(got, dict):
        raise ValueError("образ строки — не объект JSON")
    return {str(n): v for n, v in got.items()}


__all__ = ["cols_image", "key_image", "parse"]
