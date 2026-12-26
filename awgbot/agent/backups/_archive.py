"""_archive.py — состав копии сервера AWG, сборка архива и запись шифрованного файла.

Одна копия — один шифрованный файл (`*.tgz.enc`), который разворачивает `awg-bot restore` на любом
хосте. Внутри (`tar.gz`):

- `state/backup-meta.json` — метка (`_label`): выпуск, линия и шаг схемы базы, опись шлюзов;
- `state/bot.db` — снимок базы агента (`kernel.wholedb.copy_out`) без того, что в копию не идёт по реестру
  владения; снимок не снялся — базы в копии нет, копия частичная (и в метке, и в имени файла);
- `state/ui.json` — следы интерфейса бота байтами от бота (`channels.telegram.ui_export()`), без
  разбора; бота нет или не ответил — копия без этого файла (не частичная и не отказ);
- файлы настроек агента под их именем в каталоге частей (`agent/<файл>.yaml`); файл есть, а не прочитан, — копии нет,
  как у файлов службы хоста;
- файлы набора `backup` службы хоста под их именами (`awg/<интерфейс>.conf`, `root/gw-<линк>.conf`,
  файлы каталога части бота). Файл набора есть, а не прочитан, — служба хоста отказывает всей выгрузкой,
  и копии нет (`HostRefused` уходит вызывающему).

Без фразы файла нет: открытых копий не бывает. В каталоге копий остаются последние `KEEP` снятых
модулем (последняя полная — всегда: частичная полную не вытесняет); присланный файл для восстановления
ротация не трогает.
"""
from __future__ import annotations

import errno
import io
import json
import logging
import os
import secrets
import tarfile
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from awgbot.agent.backups import _crypto, _files, _label, _prints
from awgbot.agent.backups._ctx import Ctx
from awgbot.agent.backups.model import conf_names
from awgbot.agent.backups.plan import DB_LINE
from awgbot.agent.backups.store import PHRASE
from awgbot.agent.kernel.clock import STORE_TZ
from awgbot.agent.kernel.errors import DbFileError
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.wholedb import Ro, copy_out, open_ro
from awgbot.common.clock import show_zone
from awgbot.proto.errors import ApiError, HostRefusal
from awgbot.proto.types import sys_text

log = logging.getLogger("awgbot.agent.backups")

KEEP: Final = 5
PREFIX: Final = "awg-bot-backup-"
SUFFIX: Final = ".tgz.enc"
PATTERN: Final = PREFIX + "*" + SUFFIX                 # имена копий в каталоге копий
PARTIAL: Final = "-partial"
TAG: Final = "main"
DB_NAME: Final = "state/bot.db"
UI_NAME: Final = "state/ui.json"
AGENT_PART: Final = "agent/"


class NoPhrase(Exception):
    """Ключевая фраза не задана: открытых копий нет, копия не снимается."""


@dataclass(frozen=True)
class Written:
    path: Path
    partial: bool
    prints: _prints.Prints


def _ifaces(ctx: Ctx) -> tuple[str, list[str]]:
    """Основной интерфейс сервера и интерфейс окна переезда, пока он заведён, — их конфиги идут в копию."""
    got = ctx.peers.ifaces()
    return (next((str(i.name) for i in got if i.role == "main"), ""),
            [str(i.name) for i in got if i.role == "moving"])


def host_files(ctx: Ctx, links: list[str]) -> list[tuple[str, bytes]]:
    """Файлы набора `backup` по порядку выгрузки; отказ службы хоста — `HostRefused` как есть."""
    main, window = _ifaces(ctx)
    # окно переезда — в копии: восстановление на другом сервере берёт его конфиг из копии
    fd = ctx.host.export(main, links, window)
    out: list[tuple[str, bytes]] = []
    # потоком: дескриптор бывает трубой, по которой назад не прочесть
    with os.fdopen(fd, "rb") as f, tarfile.open(fileobj=f, mode="r|") as tar:
        for member in tar:
            if not member.isfile():
                continue
            got = tar.extractfile(member)
            if got is not None:
                out.append((member.name, got.read()))
    return out


@dataclass(frozen=True)
class Snap:
    """Снимок базы для копии: байты (`None` — не снялся), устройства и линия базы из него — метке."""
    raw: bytes | None
    devices: dict[int, tuple[str, int | None]]
    line: str


def _facts(db: Ro) -> tuple[dict[int, tuple[str, int | None]], str]:
    try:
        rows = db.rows(("devices",), "SELECT id, public_key, twin_of FROM devices")
    except DbFileError:                                # устройства снимка не читаются — опись пуста
        rows = []
    devs = {int(r[0]): (str(r[1] or ""), int(r[2]) if r[2] is not None else None) for r in rows}
    return devs, db.state(DB_LINE)


def _snapshot(ctx: Ctx) -> Snap:
    """Снимок базы без того, что в копию не идёт; не снялся — копия без базы, частичная."""
    ctx.paths.copies.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = ctx.paths.copies / f".snap-{secrets.token_hex(8)}.db"      # снимку — новый файл: `copy_out` его заводит
    try:
        copy_out(ctx.kernel, tmp)
        with open_ro(tmp, probe=False) as db:
            devs, line = _facts(db)
        return Snap(_files.read(tmp), devs, line)
    except (DbFileError, OSError) as e:
        log.error("копия: база не снялась (%s) — копия без базы, частичная", e)
        return Snap(None, {}, "")
    finally:
        _files.remove(tmp)                             # спутников у снимка нет — их убирает `copy_out`


def _ui(ctx: Ctx) -> bytes | None:
    try:
        fd = ctx.telegram.ui_export()
    except ApiError as e:
        log.info("копия: следов интерфейса бота нет (%s) — копия без них", e.data.get("why") or e.name)
        return None
    with os.fdopen(fd, "rb") as f:
        return f.read()


def _confs(ctx: Ctx) -> list[tuple[str, bytes]]:
    root = ctx.paths.conf
    if root is None:
        return []
    out = []
    for name in conf_names():
        path = root / name
        try:
            out.append((name, _files.read(path)))
        except FileNotFoundError:
            continue
        except OSError as e:
            # тот же отказ, что у файлов службы хоста: копия без него выглядела бы полной
            raise HostRefused(HostRefusal(op="files.export", code="failed", why="read", path=str(path),
                                          detail=sys_text(errno.errorcode.get(e.errno or 0, type(e).__name__)))) from e
    return out


def archive(ctx: Ctx) -> tuple[bytes, bool, _prints.Prints]:
    """(архив, частичный ли, отпечатки того, что в нём): снимок базы не снялся — архив без базы, с меткой
    `partial`."""
    slots = ctx.slots.list()
    files = host_files(ctx, [str(s.link) for s in slots])         # отказ службы хоста — до снимка базы
    confs = _confs(ctx)                                           # и непрочитанный файл настроек — тоже
    prints = _prints.current(ctx)
    snap = _snapshot(ctx)
    raw_db = snap.raw
    label = _label.build(ctx, slots, dict(files), raw_db, snap.devices, snap.line)
    stamp = int(ctx.clock.now().timestamp())
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        def add(name: str, raw: bytes, mode: int = 0o600) -> None:
            ti = tarfile.TarInfo(name)
            ti.size, ti.mode, ti.mtime = len(raw), mode, stamp
            tar.addfile(ti, io.BytesIO(raw))
        add(_label.NAME, json.dumps(label, ensure_ascii=False).encode(), 0o644)
        if raw_db is not None:
            add(DB_NAME, raw_db)
        ui = _ui(ctx)
        if ui is not None:
            add(UI_NAME, ui)
        for name, raw in confs:
            add(name, raw, 0o644)
        for name, raw in files:
            add(name, raw)
    return buf.getvalue(), raw_db is None, prints


def write(ctx: Ctx) -> Written:
    """Собрать, зашифровать и положить в каталог копий (без ротации); без фразы — `NoPhrase`, файла нет."""
    phrase = ctx.store.get(PHRASE)
    if not phrase:
        raise NoPhrase()
    raw, partial, prints = archive(ctx)
    local = ctx.clock.now().astimezone(show_zone(ctx.conf.tz(), STORE_TZ))
    name = f"{PREFIX}{TAG}{PARTIAL if partial else ''}-{local.strftime('%Y%m%d_%H%M%S')}{SUFFIX}"
    dst = ctx.paths.copies / name
    _files.write_private(dst, _crypto.encrypt(raw, phrase))
    return Written(dst, partial, prints)                   # ротацию зовёт вызывающий — после сверки занятости


def copies(folder: Path) -> list[Path]:
    """Копии каталога, новые первыми."""
    found = [p for p in folder.glob(PATTERN) if p.is_file()]
    return sorted(found, key=lambda p: (_mtime(p), p.name), reverse=True)


def _mtime(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


def rotate(folder: Path) -> None:
    """Последние `KEEP` копий; последняя полная остаётся, сколько бы частичных ни легло после неё."""
    found = copies(folder)
    full = next((f for f in found if PARTIAL + "-" not in f.name), None)
    for old in found[KEEP:]:
        if old != full:
            _files.remove(old)


__all__ = ["DB_NAME", "KEEP", "NoPhrase", "PATTERN", "UI_NAME", "Written", "archive", "copies",
           "host_files", "rotate", "write"]
