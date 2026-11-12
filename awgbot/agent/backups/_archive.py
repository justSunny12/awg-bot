"""
_archive.py — копии (см. __init__): состав копии сервера AWG, сборка архива и
запись шифрованного файла.

Одна резервная копия — один шифрованный файл (*.tgz.enc), который
разворачивает `awg-bot restore` на любом хосте: метка state/backup-meta.json
(схема 3; поля базы и правило приёма — `_accept`),
state/bot.db, state/conf/*.yaml (все настройки, из UI и не из UI),
state/env (токены и id админа), awg/<iface>.conf (интерфейс AWG сервера и
сторона ВПС каждого линка) и root/gw-<линк>.conf (выданные шлюзовые стороны).
Сборщик один — копия из чата, по почте, по событию и `awg-bot backup`
(tools/snapshot). Открытых копий нет: без фразы файла нет. В каталоге копий
остаются последние KEEP_BACKUPS.

Снимок базы — оператор всей базы: backup API SQLite в отдельный файл рядом с
базой и вырезка в нём того, что в копию не идёт (по реестру владения). Файлы
хоста (настройки, окружение, конфиги линков, каталог копий) читает и пишет порт
`Files`.
"""
from __future__ import annotations

import io
import json
import logging
import os
import sqlite3
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING

from awgbot.agent.backups import _accept
from awgbot.agent.backups._crypto import BackupKeyMissing, enc_kwargs
from awgbot.agent.backups._ports import Files
from awgbot.agent.kernel import state as _state
from awgbot.proto import owners

if TYPE_CHECKING:
    from awgbot.agent.backups.ops import Backups

log = logging.getLogger("awgbot.backup")

META_NAME = "state/backup-meta.json"
KEEP_BACKUPS = 5
PARTIAL_MARK = "-partial"

Extra = list[tuple[str, bytes]]


def strip_foreign_share(con: sqlite3.Connection) -> None:
    """Что в копию не идёт — ровно по реестру владения (`backup = "out"`): ключи
    состояния, семейства ключей и таблицы (имя — по первой, исторической группе).

    1. Пакет второй стороны (`rsv_pkg_in`: доля, поколение, отпечаток) и
       стороны линков её шлюзов (`rsv_guest_links`: ключи, PSK) — копия о своих
       данных. После восстановления `st` без пакета заставит основу прислать
       его заново, а новая сессия — переиздать стороны обменом `slots`;
       половинная запись (поколение без доли, сторона без ключа) выглядела бы
       для основы как «всё доставлено».
    2. Снимки списков событий (`list_snap:…`, экран «весь список») — следы
       интерфейса, а не данные.
    3. Эпоха и журнал данных (`jrn_*`) — о живом процессе: восстановленная база
       стартует держателем, сверка с резервом даст снимок со сбросом.
    4. Кворум (`rsv_quorum`, `rsv_probes`, `rsv_qkeys`, `rsv_qlog`): закрытые ключи
       зондов и точки второй стороны в копию не идут; восстановленный сервер
       собирает состав, зонды и ключи кворума заново.

    База без таблиц состояния (копия до них): ключи не снимаются — и дальше
    ничего не трогается, архив уходит таким, каким был."""
    reg = owners.load()
    try:
        _state.delete_many(con, reg.state_forms(backup="out"))
        con.commit()
    except Exception:                                          # noqa: BLE001 — схема без таблиц состояния
        return
    for prefix in reg.state_prefixes(backup="out"):
        try:
            _state.delete_prefix(con, prefix)
            con.commit()
        except Exception:                                      # noqa: BLE001 — схема без таблиц состояния
            pass
    for table in reg.tables("backup", "out"):
        try:
            con.execute(f"DELETE FROM {table}")
            con.commit()
        except Exception:                                      # noqa: BLE001 — схема старше эпохи
            pass


def role() -> str:
    """Роль в метке: копии бывают только у сервера AWG."""
    return "main"


def db_snapshot_bytes(path: str | Path) -> bytes | None:
    """Содержимое БД целиком, включая незачекпоинченный WAL: backup API
    SQLite снимает согласованную копию и на работающем боте. Побайтовое
    чтение файла отдавало базу без последних транзакций (устройства без
    ключей после восстановления). Нет файла — None."""
    path = str(path)
    if not os.path.exists(path):
        return None
    fd, tmp = tempfile.mkstemp(prefix=".snap-", suffix=".db", dir=os.path.dirname(path) or None)
    os.close(fd)
    try:
        src = sqlite3.connect(path)
        try:
            dst = sqlite3.connect(tmp)
            try:
                src.backup(dst)
                strip_foreign_share(dst)
            finally:
                dst.close()
        finally:
            src.close()
        with open(tmp, "rb") as f:
            return f.read()
    finally:
        for suffix in ("", "-journal", "-wal", "-shm"):
            try:
                os.unlink(tmp + suffix)
            except OSError:
                pass


def extra(m: Backups) -> Extra:
    """Что кладём в копию сверх БД/conf/env. Один список на все случаи:
    копия из чата, по почте и `awg-bot backup` (tools/snapshot.py)."""
    out: Extra = []

    def add_file(path: str, name: str) -> None:
        try:
            out.append((name, m.p.files.read(Path(path))))
        except OSError:
            pass

    # конфиг awg-интерфейса (единственная копия вне сервера)
    conf = m.p.host.awg_conf()
    if conf is not None:
        out.append((f"awg/{m.p.setup.awg_interface()}.conf", conf.encode("utf-8")))
    # линки шлюзов: без них новая машина не соберёт ни один бандл и не
    # примет ни одну сессию канала — восстановление кончалось бы переустановкой шлюзов
    for gw in m.p.slots.gateways():
        add_file(os.path.join(m.p.label.root_dir(), f"gw-{gw.link_if}.conf"), f"root/gw-{gw.link_if}.conf")
        add_file(os.path.join(m.p.setup.awg_dir(), f"{gw.link_if}.conf"), f"awg/{gw.link_if}.conf")
    # линк пары серверов (резерв): без него восстановленный сервер не выйдет
    # на связь с резервом; чужой пакет, доли и хранилище гостя в бэкап не идут
    peer = m.p.reserve.peer()
    if peer is not None:
        add_file(os.path.join(m.p.setup.awg_dir(), f"{peer.get('pair_if') or 'awgpair'}.conf"),
                 f"awg/{peer.get('pair_if') or 'awgpair'}.conf")
    return out


def archive(m: Backups, more: Extra | None = None) -> tuple[bytes, bool]:
    """(архив, частичный ли): снимок базы не снялся — архив без state/bot.db,
    с меткой partial в описи."""
    import tarfile
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        def add(name: str, raw: bytes, mode: int = 0o600) -> None:
            ti = tarfile.TarInfo(name)
            ti.size = len(raw)
            ti.mode = mode
            ti.mtime = int(time.time())
            tar.addfile(ti, io.BytesIO(raw))
        # Метка ВНУТРИ архива (схема 3: опись шлюзов, линия базы, шаг и
        # редакция схемы базы): имя файла не в счёт — его переименуют, а
        # восстановление читает отсюда.
        partial = False
        raw_db: bytes | None
        try:
            raw_db = m.p.hooks.snapshot(m.p.setup.db_path())
        except Exception as e:                    # noqa: BLE001 — sqlite3.Error, OSError
            log.error("копия: БД не снялась (%s) — архив без state/bot.db, помечен частичным", e)
            raw_db, partial = None, True
        label = m.p.label.build(role())
        got = _accept.head(raw_db)
        if got is not None:                       # шаг и редакция схемы — той базы, что легла в копию
            label["db_step"], label["db_rev"] = got
        if partial:
            label["partial"] = True               # восстановлению и человеку: базы в копии нет
        add(META_NAME, json.dumps(label, ensure_ascii=False).encode(), 0o644)
        if raw_db is not None:
            add("state/bot.db", raw_db)
        for p in m.p.files.conf_yamls(m.p.setup.conf_dir()):
            try:
                add(f"state/conf/{os.path.basename(p)}", m.p.files.read(Path(p)), 0o644)
            except OSError:
                pass
        env = m.p.setup.env_path()
        if env is not None:
            try:
                add("state/env", m.p.files.read(env))
            except OSError:
                pass
        for name, raw in (more or []):
            add(name, raw)
    return buf.getvalue(), partial


def write_archive(m: Backups, tag: str, more: Extra | None = None) -> list[str]:
    """Собрать архив, зашифровать и положить в каталог копий. Открытых копий
    нет: без секрета — BackupKeyMissing, файла нет. Возвращает список из
    одного пути — вызывающие ждут список."""
    enc = enc_kwargs(m)
    if enc is None:
        raise BackupKeyMissing("нет секрета шифрования")
    folder = m.p.setup.backup_dir()
    m.p.files.mkdir(folder)
    stamp = m.clock.now().strftime("%Y%m%d_%H%M%S")
    raw, partial = archive(m, more)
    # частичная — и в имени: ротация не вытесняет ради неё последнюю полную
    dst = folder / f"awg-bot-backup-{tag}{PARTIAL_MARK if partial else ''}-{stamp}.tgz.enc"
    # 0600 с первого байта и без обрезка при ENOSPC (write_bytes + chmod давали и то, и другое)
    m.p.files.write_private(dst, m.p.crypt.encrypt(raw, enc))
    m.live.partial = partial                   # подписи копии: предупредить админа
    rotate(m.p.files, m.p.setup.backup_dir())
    return [str(dst)]


def rotate(files: Files, folder: Path) -> None:
    """В каталоге копий — последние KEEP_BACKUPS снятых ботом (файл из чата
    для восстановления не трогается). Последняя полная остаётся, сколько бы
    частичных (без базы) ни легло после неё."""
    found = sorted(files.glob(folder, "awg-bot-backup-*.tgz.enc"), key=files.mtime, reverse=True)
    full = next((f for f in found if PARTIAL_MARK + "-" not in f.name), None)
    for old in found[KEEP_BACKUPS:]:
        if old == full:
            continue
        try:
            files.unlink(old)
        except OSError:
            pass
