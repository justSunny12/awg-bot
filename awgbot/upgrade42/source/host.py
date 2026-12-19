"""host.py — хост вокруг установки 4.2.0: версия кода, место на дисках, юниты и кто слушает порт DNS.

Процессов программа не запускает: ответы systemd и ss снимает установщик и кладёт файлами в один каталог — ровно выводом
команд, без разбора в оболочке:

    units   systemctl show -p Id,Names,LoadState,ActiveState,UnitFileState,FragmentPath,MainPID -- ЮНИТ…
    listen  ss -H -lntup 'sport = :53'

Команда не удалась — файла нет, и это отказ: «не спросили» и «нет» — разные ответы. Юниты — службы, таймеры (проба
файервола — `FW_TRIAL`) и сокеты, только экземпляры: о самом шаблоне `имя@.service` systemctl не отвечает.
"""
from __future__ import annotations

import os
import re
import stat
from pathlib import Path
from typing import Final, NamedTuple

from ..errors import SourceError
from .files import Tree

CODE: Final = "/opt/awg-bot/awgbot/__version__.py"
_VERSION: Final = re.compile(r"""^__version__\s*=\s*(["'])([^"'\\]+)\1\s*(?:#.*)?$""", re.MULTILINE)
FW_TRIAL: Final = "awg-bot-fw-rollback.timer"       # идёт, пока администратор не подтвердил вход
# `MainPID` systemd называет только у служб
_FIELDS: Final = frozenset({"Id", "Names", "LoadState", "ActiveState", "UnitFileState", "FragmentPath"})
_HOLDER: Final = re.compile(r'\("((?:[^"\\]|\\.)*)",pid=(\d+),fd=\d+\)')


class Unit(NamedTuple):
    """Юнит словами systemd: `load` `not-found` — такого юнита нет; `pid` — 0 у того, что не служба или не работает."""
    name: str
    load: str
    active: str
    enabled: str
    path: str
    pid: int


class Listener(NamedTuple):
    """Кто слушает: `holders` — процессы (имя, номер); пусто — ss держателя не назвал."""
    proto: str
    address: str
    port: int
    holders: tuple[tuple[str, int], ...]


class Space(NamedTuple):
    """Файловая система пути: `device` — её номер (у двух путей один — место общее), `free` — байт доступно."""
    device: int
    free: int


def version(tree: Tree) -> str | None:
    """Выпуск установленного кода — из текста, без исполнения; `None` — файла нет."""
    text = tree.text(CODE)
    if text is None:
        return None
    found = _VERSION.findall(text)
    if len(found) != 1:
        raise SourceError(CODE, "unreadable", "version")
    return str(found[0][1])


# ── ответы системы ──────────────────────────────────────────────────────────

def _answer(tree: Tree, where: str, name: str) -> str:
    text = tree.text(f"{where}/{name}")
    if text is None:
        raise SourceError(f"{where}/{name}", "missing")
    return text


def units(tree: Tree, where: str, asked: tuple[str, ...]) -> dict[str, Unit]:
    """Юниты, о которых спрашивали: псевдониму systemd отвечает основным именем, здесь он остаётся под спрошенным. Нет
    ответа хоть об одном или ответ неполон — отказ."""
    found: dict[str, Unit] = {}
    for block in re.split(r"\n\s*\n", _answer(tree, where, "units").strip()):
        fields = {k: v for k, eq, v in (line.partition("=") for line in block.splitlines()) if eq}
        pid = fields.get("MainPID", "" if fields.get("Id", "").endswith(".service") else "0")
        if not _FIELDS <= fields.keys() or not pid.isdecimal():
            raise SourceError(f"{where}/units", "unreadable", "block")
        unit = Unit(fields["Id"], fields["LoadState"], fields["ActiveState"], fields["UnitFileState"],
                    fields["FragmentPath"], int(pid))
        found |= {name: unit for name in (fields["Id"], *fields["Names"].split())}
    for name in asked:
        if name not in found:
            raise SourceError(f"{where}/units", "unreadable", name)
    return {name: found[name] for name in asked}


def listeners(tree: Tree, where: str) -> tuple[Listener, ...]:
    """Слушатели порта DNS; пустой ответ — порт свободен."""
    out = []
    for n, line in enumerate(_answer(tree, where, "listen").splitlines(), 1):
        if not line.strip():
            continue
        cells = line.split(None, 6)
        address, colon, port = cells[4].rpartition(":") if len(cells) > 5 else ("", "", "")
        if not colon or not port.isdecimal():
            raise SourceError(f"{where}/listen", "unreadable", f"line {n}")
        holders = tuple((name, int(pid)) for name, pid in _HOLDER.findall(cells[6] if len(cells) > 6 else ""))
        out.append(Listener(cells[0], address.partition("%")[0].strip("[]"), int(port), holders))
    return tuple(out)


# ── место ───────────────────────────────────────────────────────────────────

def space(root: Path, path: str) -> Space:
    """Файловая система, на которой лежит `path` или ближайший существующий его предок."""
    at = root / path.lstrip("/")
    while not at.exists() and at != root:
        at = at.parent
    try:
        fs = os.statvfs(at)
        return Space(at.stat().st_dev, fs.f_bavail * fs.f_frsize)
    except OSError as e:
        raise SourceError(path, "unreadable", type(e).__name__) from None


def _taken(st: os.stat_result) -> int:
    """Сколько файл займёт на диске: мелкий занимает блок целиком, разреженный в копии — всю длину."""
    return max(st.st_size, st.st_blocks * 512)


def size(root: Path, path: str, skip: tuple[str, ...] = ()) -> int:
    """Сколько байт займёт копия пути (файл или каталог целиком, без перехода по ссылкам); нет его — 0. `skip` — пути,
    которые в копию не идут. Каталог, который не прочитался, — отказ: недосчитанное место кончится посреди копии."""
    def refuse(e: OSError) -> None:
        raise SourceError(path, "unreadable", type(e).__name__) from None

    top = root / path.lstrip("/")
    skipped = {str(root / s.lstrip("/")) for s in skip}
    try:
        if not stat.S_ISDIR(top.lstat().st_mode):
            return _taken(top.lstat())
    except FileNotFoundError:
        return 0
    except OSError as e:
        refuse(e)
    total = 0
    for at, dirs, names in os.walk(top, onerror=refuse):
        dirs[:] = [d for d in dirs if f"{at}/{d}" not in skipped]
        for name in (*names, *dirs):
            if f"{at}/{name}" not in skipped:
                try:
                    total += _taken(os.lstat(f"{at}/{name}"))
                except FileNotFoundError:
                    continue                                                       # работающий бот убрал свой файл
    return total
