"""meta.py — метаданные выпуска: JSON-ассет `awg-bot-release.json` рядом с поставкой.

Условия обновления (адресаты, минимумы, поколение ядра, линия) читаются из него, а не из тела журнала: тело —
для людей. Ассет лежит вне архива — его читают до скачивания поставки. Целостность — как у поставки:
`assets[].digest` от GitHub.

Схема 2:
    {"schema": 2, "version": "5.0.1", "awg_gen": 1, "compat_floor": "5.0.0",
     "roles": {"main": {"requires": "5.0.0"}, "gw": {"requires": "5.0.0"}}}
Есть ключ роли — выпуск ей адресован; `requires` обязателен (минимум для прямого прыжка). `compat_floor` —
линия совместимости поставки, обязательна: внутри линии выпуски совместимы, смена совместимости — смена линии;
выпуск без неё или с полем не по форме версии в три цифры не рассматривается, как битые метаданные. Условий одной
роли на версию другой нет: поля, которых разбор не знает, пропускаются, как и неизвестные роли (нужна хотя бы одна известная); новые поля добавляются с тем же номером
схемы. Битый ассет не рассматривается никогда: это ошибка выпуска или подмена.

Причина отказа разбора — кодом `MetaError.why` (`MetaBad`; в договор — `Skipped.detail`, слова — у того, кто
показывает); текст исключения — для терминала инструмента выпуска (`tools/release_meta.py`) и сторожа журнала.
"""
from __future__ import annotations

import json
import re
from typing import Any, Literal

from awgbot.agent.updates.model import MetaBad

SCHEMA = 2
META_MAX = 16 * 1024                # байт: больше — не метаданные
ROLES = ("main", "gw")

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
    roles = meta.get("roles")
    if not isinstance(roles, dict) or not roles:
        raise MetaError("нет адресатов", why="no_roles")
    known = [r for r in roles if r in ROLES]
    if not known:
        raise MetaError("нет ни одной известной роли", why="no_known_role")
    for role in known:                    # неизвестные роли — пропуск: вперёд-совместимость
        data = roles[role]
        if not isinstance(data, dict):
            raise MetaError(f"роль {role}: не объект", why="role_not_object")
        req = data.get("requires")
        if not isinstance(req, str) or not _VER34.match(req):
            raise MetaError(f"роль {role}: нет минимума", why="role_no_requires")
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


def requires(meta: dict[str, Any]) -> dict[str, tuple[int, ...]]:
    """{'main': (5,0,0), …} — адресаты и их минимумы."""
    return {r: _ver(d["requires"]) for r, d in meta["roles"].items() if r in ROLES}


def compat_floor(meta: dict[str, Any]) -> str:
    """Линия совместимости поставки («5.0.0») или пусто — не названа."""
    raw = meta.get("compat_floor")
    return raw if isinstance(raw, str) and _VER3.match(raw) else ""


__all__ = ["META_MAX", "MetaError", "SCHEMA", "check", "compat_floor", "parse", "requires"]
