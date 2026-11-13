"""ui.py — часть пакета merge (см. __init__): следы интерфейса бота при восстановлении копии.

Меню чатов, служебные сообщения и история меню прежде лежали в базе копии и
восстанавливались вместе с ней: на той же линии основа итога — текущая база, и следы
оставались текущими; на другой линии основа — база копии, и следы становились её (а
снимков списков не было: в копию они не шли). Теперь следы — в хранилище бота рядом с
базой, а копия несёт их файлом `state/ui.json`; у копии выпуска 4.x, чью базу перевёл
шаг схемы, они лежат файлом переноса рядом с её базой — тем же видом.

Правило то же: на той же линии файла приёма нет — хранилище бота не трогается; на
другой линии рядом с базой распакованной копии ложится файл приёма с областью `all`
(хранилище станет ровно следами копии, а если их в копии нет — пустым), и раскладка
кладёт его рядом с живой базой: хранилище заберёт его при первом открытии после старта.
Как и слияние, пишет только в распакованную копию. Следы — не данные: не прочитанный
файл копии оставляет хранилище как есть (строка журнала), восстановление не срывается.
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any

from awgbot.common import uihand, uiport
from awgbot.proto import owners

UI_NAME = os.path.join("state", "ui.json")
_BASE = os.path.join("state", "bot.db")

log = logging.getLogger("awgbot.backup")


def _read(path: str) -> dict[str, Any] | None:
    """Содержимое файла следов копии; нет файла — пусто ({}), не прочитан — None."""
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        log.warning("восстановление: следы интерфейса %s не прочитаны: %s — меню бота не трогаю", path, e)
        return None
    if not isinstance(data, dict) or data.get("format") != uihand.FORMAT \
            or not isinstance(data.get("ui_state", []), list) or not isinstance(data.get("state", {}), dict):
        log.warning("восстановление: следы интерфейса %s не того вида — меню бота не трогаю", path)
        return None
    return data


def lay(copy_dir: str, same_line: bool) -> str:
    """Файл приёма следов рядом с базой распакованной копии (путь) или пусто — следы не
    трогаются (та же линия, файл копии не прочитан, запись не удалась)."""
    base = os.path.join(copy_dir, _BASE)
    intake = uiport.intake_for_base(base)
    try:
        os.unlink(intake)                                     # остаток прерванного слияния — заново
    except FileNotFoundError:
        pass
    if same_line:
        return ""
    found: dict[str, Any] | None = {}
    for src in (os.path.join(copy_dir, UI_NAME), uiport.paths_for_base(base)[1]):
        found = _read(src)
        if found is None or found:
            break
    if found is None:
        return ""
    data = uihand.without(found or uihand.empty(), owners.load().state_prefixes(backup="out"))
    try:
        uihand.write_file(intake, uihand.intake_text(data, uihand.ALL))
    except OSError as e:
        log.warning("восстановление: следы интерфейса не подготовлены: %s — меню бота не трогаю", e)
        return ""
    return intake
