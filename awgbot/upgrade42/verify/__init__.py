"""verify — сверка собранного с 4.2.0 (V-1…V-32): независимо от правил переноса, от того же снимка базы.

`verify` — выход сборки рядом: любое расхождение — отказ до переключения. `placed` — то же на местах 5.0.0, до первого
запуска: файлы те же, что сверены, владельцы и режимы — из перечня, и базу 5.0.0 открывает.
"""
from __future__ import annotations

import grp
import os
import pwd
import shutil
import stat
from pathlib import Path
from typing import Callable, Final, Iterator

from .. import target
from ..admission.server import admin
from ..catalog import Role
from ..errors import SourceError
from ..move.run import DONE, ROOT, WAS
from ..site import DB, Site
from ..source import interfaces
from ..source import state as source
from ..source.db import Base
from . import files, limits, net, people, state
from .frame import Diff, Seen, is_stored

_TRY: Final = "try"
_USERS: Final = {"agent": "awg-agent", "root": "root"}
_Point = Callable[[Seen], Iterator[Diff]]
_SERVER: Final[tuple[_Point, ...]] = (people.who, people.codes, people.devices, limits.blocks, limits.histories, limits.traffic,
                                      net.slots, net.access, net.alive, files.generation, files.feeds)
_GATEWAY: Final[tuple[_Point, ...]] = (people.gateway, files.own_lists)


def _ready(out: Path) -> None:
    if not (out / DONE).is_file():
        raise SourceError(str(out / DONE), "missing")


def _sound(base: Base) -> Iterator[Diff]:
    found = base.sound()
    if not found.whole:
        yield Diff(1, "integrity_check")
    yield from (Diff(2, table) for table in found.loose)
    if found.version != target.version():
        yield Diff(3, "user_version")


def _sides(site: Site, out: Path) -> Iterator[Diff]:
    with Base(out / WAS) as old, Base(out / ROOT / DB[1:]) as new:
        yield from _sound(new)
        s = Seen(site, old, new, out / ROOT, admin=admin(site) or 0)
        s.at = next((str(b["created_at"]) for b in new.rows("identities", ("provider", "created_at")) if b["provider"] == "cli"), "")
        if not is_stored(s.at):
            yield Diff(8 if site.role == "server" else 26, "identities.created_at")
        for point in (*(_SERVER if site.role == "server" else _GATEWAY), files.settings, files.parts, files.links):
            yield from point(s)
        link = interfaces.gateway(site.conf, site.tree).link if site.role == "gateway" else None
        yield from state.keys(s, linked=bool(link and link.peers), feeds=files.feeds_due(site.tree) is not None)
        yield from (Diff(30, name) for name in source.read(old).unknown)
        yield from (Diff(30, table) for table in sorted(new.filled() - s.checked - {"sqlite_sequence"}))


def _opens(role: Role, out: Path, root: Path) -> Iterator[Diff]:
    """V-31 — на одноразовой копии: рабочую базу проверка на запись не открывает."""
    db, work = root / DB[1:], out / _TRY
    with Base(db) as base:
        keys = {t: tuple(str(r["key"]) for r in base.rows(t, ("key",))) for t in sorted(base.shape().tables) if t.startswith("st_")}
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(mode=0o700)
    try:
        target.opens(db, root / files.ETC[1:], work, role, keys)
    except Exception as e:                                 # noqa: BLE001 — чужой текст не показываем: в нём бывают значения
        yield Diff(31, type(e).__name__)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def verify(site: Site, out: Path) -> tuple[Diff, ...]:
    """Все расхождения по порядку пунктов, без повторов; пусто — сошлось."""
    _ready(out)
    found = list(_sides(site, out))
    return tuple(sorted({*found, *_opens(site.role, out, out / ROOT)}))


def _whose(st: os.stat_result) -> tuple[str, str]:
    """Имена владельца и группы; нет в учётных записях — пусто."""
    try:
        return pwd.getpwuid(st.st_uid).pw_name, grp.getgrgid(st.st_gid).gr_name
    except KeyError:
        return "", ""


def placed(root: Path, out: Path) -> tuple[Diff, ...]:
    """Файлы на местах — те же байты, что сверены, с владельцем и режимом из перечня, остатков 4.2.0 рядом нет; базу открывает 5.0.0. Настроек и
    базы 4.2.0 на местах уже нет, поэтому роль — из сверенного файла."""
    _ready(out)
    found: list[Diff] = []
    role: Role = "gateway" if "AWG_CORE_ROLE=gateway\n" in (out / ROOT / files.CORE[1:]).read_text() else "server"
    found.extend(files.left(root, role))
    for line in (out / "owners").read_text().splitlines():
        owner, mode, path = line.split(" ", 2)
        at = root / path[1:]
        try:
            st = at.lstat()
            same = stat.S_ISREG(st.st_mode) and at.read_bytes() == (out / ROOT / path[1:]).read_bytes()
        except OSError:
            same = False
        if not same:
            found.append(Diff(1 if path == DB else 29, path))
        elif (stat.S_IMODE(st.st_mode), *_whose(st)) != (int(mode, 8), _USERS[owner], _USERS[owner]):
            found.append(Diff(28, path))
    return tuple(sorted(found)) or tuple(_opens(role, out, root))
