"""
archive.py — часть пакета backup (см. __init__): состав копии сервера AWG,
сборка архива и запись шифрованного файла.

Одна резервная копия — один шифрованный файл (*.tgz.enc), который
разворачивает `awg-bot restore` на любом хосте: метка state/backup-meta.json
(meta), state/bot.db, state/conf/*.yaml (все настройки, из UI и не из UI),
state/env (токены и id админа), awg/<iface>.conf (интерфейс AWG сервера и
сторона ВПС каждого линка) и root/gw-<линк>.conf (выданные шлюзовые стороны).
Сборщик один — копия из чата, по почте, по событию и `awg-bot backup`
(tools/snapshot). Открытых копий нет: без фразы файла нет. В каталоге копий
остаются последние KEEP_BACKUPS.
"""
from __future__ import annotations

import logging
import time

from awgbot.agent.kernel import state as _state
from awgbot.common import config
from awgbot.proto import owners
from awgbot.util import timeutil

from .crypto import BackupKeyMissing

log = logging.getLogger("awgbot.backup")



def _strip_foreign_share(con) -> None:
    """Что в копию не идёт, тремя группами (имя — по первой, исторической).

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
       собирает состав, зонды и ключи кворума заново."""
    from awgbot.infra.db import listsnap
    for key in ("rsv_pkg_in", "rsv_guest_links", "rsv_jrn_in", "rsv_jrn_out", "rsv_quorum", "rsv_probes", "rsv_qkeys", "rsv_qlog",
                "rsv_rfpeer"):
        try:
            _state.delete(con, key)
            con.commit()
        except Exception:                                      # noqa: BLE001 — схема без таблиц состояния
            return
    try:
        _state.delete_prefix(con, listsnap.PREFIX)
        con.commit()
    except Exception:                                          # noqa: BLE001 — схема без таблиц состояния
        pass
    # и таблицы, которых в копии нет по реестру владения (backup = "out")
    for table in ("jrn_meta", "jrn_events", "jrn_tail", "jrn_counts", "jrn_seen", *owners.load().tables("backup", "out")):
        try:
            con.execute(f"DELETE FROM {table}")
            con.commit()
        except Exception:                                      # noqa: BLE001 — схема старше эпохи
            pass

class BackupArchiveMixin:
    META_NAME = "state/backup-meta.json"

    @staticmethod
    def backup_role() -> str:
        """Роль в метке: копии бывают только у сервера AWG."""
        return "main"

    @staticmethod
    def db_snapshot_bytes(path) -> bytes | None:
        """Содержимое БД целиком, включая незачекпоинченный WAL: backup API
        SQLite снимает согласованную копию и на работающем боте. Побайтовое
        чтение файла отдавало базу без последних транзакций (устройства без
        ключей после восстановления). Нет файла — None."""
        import os
        import sqlite3
        import tempfile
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
                    _strip_foreign_share(dst)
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

    def backup_extra(self) -> list[tuple[str, bytes]]:
        """Что кладём в копию сверх БД/conf/env. Один список на все случаи:
        копия из чата, по почте и `awg-bot backup` (tools/snapshot.py)."""
        import os
        extra: list[tuple[str, bytes]] = []

        def add_file(path: str, name: str) -> None:
            try:
                with open(path, "rb") as f:
                    extra.append((name, f.read()))
            except OSError:
                pass

        # конфиг awg-интерфейса (единственная копия вне сервера)
        from awgbot.infra import awg
        try:
            conf = awg.read_local(config.CONF_PATH)
            extra.append((f"awg/{config.AWG_INTERFACE}.conf", conf.encode("utf-8")))
        except awg.AwgError:
            pass
        # линки шлюзов: без них новая машина не соберёт ни один бандл и не
        # примет ни одну сессию канала — восстановление кончалось бы переустановкой шлюзов
        from . import meta as _meta
        for gw in self.db.gateways():
            add_file(os.path.join(_meta.ROOT_DIR, f"gw-{gw.link_if}.conf"), f"root/gw-{gw.link_if}.conf")
            add_file(os.path.join(config.AWG_DIR, f"{gw.link_if}.conf"), f"awg/{gw.link_if}.conf")
        # линк пары серверов (резерв): без него восстановленный сервер не выйдет
        # на связь с резервом; чужой пакет, доли и хранилище гостя в бэкап не идут
        peer = self.db.reserve_peer() if hasattr(self.db, "reserve_peer") else None
        if peer is not None:
            add_file(os.path.join(config.AWG_DIR, f"{peer.get('pair_if') or 'awgpair'}.conf"),
                     f"awg/{peer.get('pair_if') or 'awgpair'}.conf")
        return extra

    def build_backup_archive(self, extra: list[tuple[str, bytes]] | None = None) -> bytes:
        return self._build_backup_archive(extra)[0]

    def _build_backup_archive(self, extra: list[tuple[str, bytes]] | None = None) -> tuple[bytes, bool]:
        """(архив, частичный ли): снимок базы не снялся — архив без state/bot.db,
        с меткой partial в описи."""
        import glob
        import io
        import json
        import os
        import tarfile
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            def add(name: str, raw: bytes, mode: int = 0o600) -> None:
                ti = tarfile.TarInfo(name)
                ti.size = len(raw)
                ti.mode = mode
                ti.mtime = int(time.time())
                tar.addfile(ti, io.BytesIO(raw))
            # Метка ВНУТРИ архива (схема 2, опись шлюзов, линия базы): имя
            # файла не в счёт — его переименуют, а восстановление читает отсюда.
            from . import meta as _meta
            partial = False
            try:
                raw_db = self.db_snapshot_bytes(config.DB_PATH)
            except Exception as e:                    # noqa: BLE001 — sqlite3.Error, OSError
                log.error("копия: БД не снялась (%s) — архив без state/bot.db, помечен частичным", e)
                raw_db, partial = None, True
            label = _meta.build(getattr(self, "db", None), self.backup_role())
            if partial:
                label["partial"] = True               # восстановлению и человеку: базы в копии нет
            add(self.META_NAME, json.dumps(label, ensure_ascii=False).encode(), 0o644)
            if raw_db is not None:
                add("state/bot.db", raw_db)
            for p in sorted(glob.glob(os.path.join(str(config.CONF_DIR), "*.yaml"))):
                try:
                    add(f"state/conf/{os.path.basename(p)}", open(p, "rb").read(), 0o644)
                except OSError:
                    pass
            if config.ENV_PATH is not None:
                try:
                    add("state/env", config.ENV_PATH.read_bytes())
                except OSError:
                    pass
            for name, raw in (extra or []):
                add(name, raw)
        return buf.getvalue(), partial

    def write_backup_archive(self, tag: str, extra: list[tuple[str, bytes]] | None = None) -> list[str]:
        """Собрать архив, зашифровать и положить в BACKUP_DIR. Открытых копий
        нет: без секрета — BackupKeyMissing, файла нет. Возвращает список из
        одного пути — вызывающие ждут список."""
        enc_kwargs = self.backup_enc_kwargs()
        if enc_kwargs is None:
            raise BackupKeyMissing("нет секрета шифрования")
        config.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        stamp = timeutil.now().strftime("%Y%m%d_%H%M%S")
        raw, partial = self._build_backup_archive(extra)
        from awgbot.util import fsatomic, secrets_util
        # частичная — и в имени: ротация не вытесняет ради неё последнюю полную
        dst = config.BACKUP_DIR / f"awg-bot-backup-{tag}{self.PARTIAL_MARK if partial else ''}-{stamp}.tgz.enc"
        # 0600 с первого байта и без обрезка при ENOSPC (write_bytes + chmod давали и то, и другое)
        fsatomic.write_private_bytes(dst, secrets_util.encrypt(raw, **enc_kwargs))
        self.__dict__["_backup_partial"] = partial    # подписи копии: предупредить админа
        self._rotate_backups()
        return [str(dst)]

    KEEP_BACKUPS = 5
    PARTIAL_MARK = "-partial"

    @classmethod
    def _rotate_backups(cls) -> None:
        """В каталоге копий — последние KEEP_BACKUPS снятых ботом (файл из чата
        для восстановления не трогается). Последняя полная остаётся, сколько бы
        частичных (без базы) ни легло после неё."""
        files = sorted(config.BACKUP_DIR.glob("awg-bot-backup-*.tgz.enc"), key=lambda p: p.stat().st_mtime,
                       reverse=True)
        full = next((f for f in files if cls.PARTIAL_MARK + "-" not in f.name), None)
        for old in files[cls.KEEP_BACKUPS:]:
            if old == full:
                continue
            try:
                old.unlink()
            except OSError:
                pass
