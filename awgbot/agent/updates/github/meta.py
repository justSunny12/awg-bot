"""meta.py — метаданные выпуска: JSON-ассет `awg-bot-release.json` рядом с поставкой.

Условия обновления (минимум, поколение ядра, линия) читаются из него, а не из тела журнала: тело —
для людей. Ассет лежит вне архива — его читают до скачивания поставки. Целостность — как у поставки:
`assets[].digest` от GitHub.

Схема 2:
    {"schema": 2, "version": "5.0.1", "awg_gen": 1, "compat_floor": "5.0.0", "requires": "5.0.0"}
Каждый выпуск — всему парку: адресата у выпуска нет, минимум один на выпуск. `requires` обязателен — минимум для
прямого прыжка на выпуск (у сервера и у шлюза одинаковый). `compat_floor` — линия совместимости поставки,
обязательна: внутри линии выпуски совместимы, смена совместимости — смена линии. Выпуск без любого из обязательных
полей или с полем не по форме не рассматривается, как битые метаданные.

Форма замораживается выпуском 5.0.0 — он её первый читатель (4.2.x любую форму 2 отвергает по номеру схемы). Дальше
она растёт только новыми полями с тем же номером схемы: поля, которых разбор не знает, пропускаются, а новое
обязательное условие ввести нельзя — стоящий читатель его пропустит. Предел размера `META_MAX` входит в
замороженное: поднять его нельзя (инструмент выпуска проверяет описание разбором своей сборки и пропустил бы
описание, которое стоящий читатель отвергнет, — выпуск стал бы барьером для линии), новые поля — в его пределах.
Битый ассет не рассматривается никогда: это
ошибка выпуска или подмена.

Причина отказа разбора — кодом `MetaError.why` (`MetaBad`; в договор — `Skipped.detail`, слова — у того, кто
показывает); текст исключения — для терминала инструмента выпуска (`tools/release_meta.py`) и сторожа журнала.
"""
from __future__ import annotations

import json
import re
from typing import Any, Literal

from awgbot.agent.updates.model import MetaBad

SCHEMA = 2
META_MAX = 16 * 1024                # байт: больше — не метаданные; заморожен с формой — поднять нельзя

_VER3 = re.compile(r"^\d+\.\d+\.\d+$")
_VER34 = re.compile(r"^\d+\.\d+\.\d+(\.\d+)?$")


class MetaError(ValueError):
    """Метаданные не прошли проверку — выпуск не рассматривается. `why` — код причины; инструмент выпуска
    бросает это же исключение своим текстом без кода (`""`)."""

    def __init__(self, text: str, *, why: Literal[MetaBad, ""] = "") -> None:
        super().__init__(text)
        self.why: Literal[MetaBad, ""] = why


def _ver(raw: Any) -> tuple[int, ...]:
    return tuple(int(x) for x in str(raw).split("."))


def check(meta: Any, tag: str) -> dict[str, Any]:
    """Проверить разобранные метаданные выпуска `tag`; вернуть их же. Отказ — `MetaError` с причиной."""
    if not isinstance(meta, dict):
        raise MetaError("не объект JSON", why="not_object")
    if meta.get("schema") != SCHEMA:
        raise MetaError(f"неизвестная схема {meta.get('schema')!r}", why="schema")
    version = meta.get("version")
    if not isinstance(version, str) or not _VER34.match(version):
        raise MetaError("нет версии", why="no_version")
    if version != str(tag).lstrip("v"):
        raise MetaError(f"версия {version} не совпадает с тегом {tag}", why="version_mismatch")
    gen = meta.get("awg_gen")
    if not isinstance(gen, int) or isinstance(gen, bool) or gen < 0:
        raise MetaError("нет поколения ядра", why="no_generation")
    floor = meta.get("compat_floor")
    if not isinstance(floor, str) or not _VER3.match(floor):
        raise MetaError("нет линии совместимости", why="no_line")
    req = meta.get("requires")
    if not isinstance(req, str) or not _VER34.match(req):
        raise MetaError("нет минимума", why="no_requires")
    return meta


def parse(raw: bytes, tag: str) -> dict[str, Any]:
    """Байты ассета → проверенные метаданные выпуска `tag` (`MetaError` — нет)."""
    if len(raw) > META_MAX:
        raise MetaError(f"больше {META_MAX // 1024} КБ", why="too_big")
    try:
        meta = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise MetaError(f"не JSON: {e}", why="not_json") from None
    return check(meta, tag)


def requires(meta: dict[str, Any]) -> tuple[int, ...]:
    """Минимум выпуска — (5, 0, 0): с него и выше на выпуск прыгают напрямую."""
    return _ver(meta["requires"])


def compat_floor(meta: dict[str, Any]) -> str:
    """Линия совместимости поставки («5.0.0») или пусто — не названа."""
    raw = meta.get("compat_floor")
    return raw if isinstance(raw, str) and _VER3.match(raw) else ""


__all__ = ["META_MAX", "MetaError", "SCHEMA", "check", "compat_floor", "parse", "requires"]
