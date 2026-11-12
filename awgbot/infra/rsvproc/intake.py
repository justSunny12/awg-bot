"""intake.py — часть пакета rsvproc (см. __init__): аргументы, вход процесса
открытия и вторая строка (конверт с K от основы) не позже срока.

Процесс запускает служба хоста: вход — файлом в её каталоге в памяти, вторая
строка — файлом рядом, который появляется, когда агент её передал; оба процесс
читает и удаляет. Без файла (ручной запуск `awg-bot reserve open`) — прежний
путь: вход — первая строка stdin (или весь stdin), вторая строка — следующая
строка stdin."""
from __future__ import annotations

import json
import os
import select
import sys
import time

from awgbot.infra.rsvproc.status import OpenError

LINE_POLL_S = 0.2                    # как часто процесс смотрит, не легла ли вторая строка


def _take(path: str) -> str:
    """Файл от службы хоста — прочитать и удалить (секреты дольше нужного не лежат)."""
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


_FRESH = frozenset({"data", "conf", "awg"})   # хранилище, только что смонтированное заново: пустые каталоги скрипта зоны
_mounted = os.path.ismount                       # тесты подменяют здесь, не глобально


def store_fresh_check() -> None:
    """Ручной запуск (без входа от службы хоста): смонтированное хранилище гостя, в
    котором есть что-то кроме пустых каталогов свежего монтирования, — отказ до любой
    записи. Его оставил прежний гость, и ссылки в нём root прошёл бы при заполнении:
    `awg-bot reserve open` перед запуском монтирует его заново пустым сам."""
    from awgbot.infra import rsvzone
    run = rsvzone.RUN_DIR
    try:
        if _mounted(run) and not _fresh(run):
            raise OpenError("хранилище гостя не пустое — оно осталось от прежнего гостевого экземпляра; "
                            "запускай `awg-bot reserve open`: он монтирует его заново", pre_m=True)
    except OSError as e:
        raise OpenError(f"хранилище гостя не прочитано: {e}", pre_m=True) from e


def _fresh(run) -> bool:
    with os.scandir(run) as it:
        for entry in it:
            if entry.name not in _FRESH or not entry.is_dir(follow_symlinks=False):
                return False
            with os.scandir(entry.path) as inner:
                if next(inner, None) is not None:
                    return False
    return True


def _read_input(path: str | None = None) -> dict:
    """Вход: файл `path` от службы хоста; без него — первая строка stdin. Не
    разобралась как строка (JSON в несколько строк при ручном запуске) — дочитать
    до конца и разобрать целиком."""
    if path:
        try:
            raw = _take(path)
        except OSError as e:
            raise OpenError(f"вход не прочитан: {e}") from e
    else:
        raw = sys.stdin.readline()
    try:
        data = json.loads(raw or "{}")
    except ValueError as e:
        if path:
            raise OpenError(f"вход не JSON: {e}") from e
        raw += sys.stdin.read()
        try:
            data = json.loads(raw or "{}")
        except ValueError as e:
            raise OpenError(f"вход не JSON: {e}") from e
    if not isinstance(data, dict):
        raise OpenError("вход не объект")
    return data


def _read_line_within(budget_s: float, path: str | None = None) -> str:
    """Вторая строка не позже срока: файл `path` от службы хоста (ждать его
    появления), без него — строка stdin. Пусто — срок (или EOF stdin: бот
    закрыл трубу при ручном запуске)."""
    deadline = time.monotonic() + budget_s
    while True:
        left = deadline - time.monotonic()
        if path:
            if os.path.exists(path):
                try:
                    return _take(path)
                except OSError:
                    return ""
            if left <= 0:
                return ""
            time.sleep(min(left, LINE_POLL_S))
            continue
        if left <= 0:
            return ""
        ready, _w, _x = select.select([sys.stdin], [], [], min(left, 5.0))
        if ready:
            return sys.stdin.readline()


def _args(argv: list[str]) -> tuple[str | None, str | None]:
    """`--input <файл>` и `--line <файл>` — их называет служба хоста; иное — отказ."""
    got: dict[str, str] = {}
    rest = list(argv)
    while rest:
        flag = rest.pop(0)
        if flag not in ("--input", "--line") or not rest or flag in got:
            raise OpenError(f"аргументы не те: {flag}")
        got[flag] = rest.pop(0)
    return got.get("--input"), got.get("--line")
