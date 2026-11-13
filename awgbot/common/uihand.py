"""uihand — передача следов интерфейса бота другому хранилищу.

Следы интерфейса (живое меню чатов, служебные сообщения, история меню, снимки списков и
записи сообщений) живут в хранилище бота — файле рядом с базой (awgbot/bot/store). Пока
они лежали в общей базе, их возили вместе с ней: реплика пакета резерва — гостю,
снимок гостя — основе при возврате, резервная копия — при восстановлении. Теперь их
везут отдельно, а получатель в чужой файл не пишет: рядом с базой получателя кладётся
файл приёма (`uiport.intake_for_base`), и хранилище забирает его при следующем открытии
одной транзакцией. Так передача не зависит от того, собран ли бот в процессе
отправителя и открыто ли хранилище получателя прямо сейчас (процесс открытия резерва,
старт гостя, слияние после остановки службы).

Вид содержимого — тот же, что у файла переноса и выгрузки хранилища (FORMAT): строки
меню `ui_state` и ключи `state` дословно. Файл приёма несёт ещё `scope`:
- `menus` — меню и служебные сообщения чатов становятся ровно такими, как в файле (чата
  в файле нет — его меню и служебных больше нет: прежде таблица меню бралась у
  реплики целиком); ключи `state` файла заменяют свои, прочие история и снимки остаются;
- `all` — хранилище становится ровно таким, как файл (прежде база подменялась целиком);
и момент `at`: два приёма одного содержимого — два разных файла, а повтор одного и того
же файла (удаление не дошло до диска) хранилище узнаёт и не применяет второй раз.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from typing import Any, Iterable

from awgbot.common import uiport

FORMAT = "awg-bot-ui/1"
MENUS = "menus"
ALL = "all"
SCOPES = (MENUS, ALL)

log = logging.getLogger("awgbot.db")


def empty() -> dict[str, Any]:
    """Пустая выгрузка: следов нет (или хранилища в процессе нет)."""
    return {"format": FORMAT, "ui_state": [], "state": {}}


def menus_only(data: dict[str, Any]) -> dict[str, Any]:
    """Только меню и служебные сообщения чатов — без истории, снимков и записей."""
    return {"format": FORMAT, "ui_state": list(data.get("ui_state") or []), "state": {}}


def without(data: dict[str, Any], prefixes: Iterable[str]) -> dict[str, Any]:
    """Выгрузка без ключей `state` с такими началами."""
    cut = tuple(prefixes)
    state = {k: v for k, v in (data.get("state") or {}).items() if not (cut and str(k).startswith(cut))}
    return {"format": FORMAT, "ui_state": list(data.get("ui_state") or []), "state": state}


def export_at(db_path: str | os.PathLike[str], *, full: bool = False) -> dict[str, Any] | None:
    """Выгрузка хранилища бота при базе (без full — меню и служебные, full — всё); бота в
    процессе нет или файл не прочитан — None (строка журнала): следы — не данные, без
    них бот рисует меню заново, а передача данных из-за них не срывается."""
    try:
        st = uiport.store_at(str(db_path))
    except LookupError:
        return None
    try:
        return dict(st.export(full=full))
    except Exception as e:                                    # noqa: BLE001 — файл хранилища повреждён или занят
        log.warning("ui: следы интерфейса при %s не выгружены: %s", db_path, e)
        return None


def intake_text(data: dict[str, Any], scope: str) -> str:
    """Содержимое файла приёма: выгрузка, область и момент передачи."""
    if scope not in SCOPES:
        raise ValueError(f"область приёма — {', '.join(SCOPES)}")
    body = {"format": FORMAT, "ui_state": list(data.get("ui_state") or []), "state": dict(data.get("state") or {}),
            "scope": scope, "at": datetime.now(timezone.utc).isoformat(timespec="microseconds")}
    return json.dumps(body, ensure_ascii=False)


def write_file(path: str | os.PathLike[str], text: str) -> None:
    """Файл атомарно: свой временный файл рядом (0600 с первого байта), fsync, подмена
    имени, fsync каталога. Читатель видит либо прежний файл, либо новый целиком."""
    target = os.path.abspath(str(path))
    folder = os.path.dirname(target)
    fd, tmp = tempfile.mkstemp(prefix=f".{os.path.basename(target)}.", dir=folder)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(text.encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    try:
        dfd = os.open(folder, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(dfd)
    except OSError:
        pass
    finally:
        os.close(dfd)


def hand_over(db_path: str | os.PathLike[str], data: dict[str, Any], scope: str) -> str:
    """Положить следы файлом приёма при базе получателя; вернуть путь файла."""
    path = uiport.intake_for_base(db_path)
    write_file(path, intake_text(data, scope))
    return path


__all__ = ["FORMAT", "MENUS", "ALL", "SCOPES", "empty", "menus_only", "without", "export_at", "intake_text",
           "write_file", "hand_over"]
