"""ops.py — резервные копии сервера AWG: исполнитель частей модуля.

Тела — функциями по частям (`_crypto`, `_archive`, `_inspect`, `_restore`,
`_events`, `_slots`, `_wait`); здесь — исполнитель с прежними именами без
приставки области для прежнего слоя. Ответы — прежние объекты; уведомления и
подпись копии — фактами (кто вышел на связь, кто не вышел, что сказать в
подписи), тексты строит прежний слой. Слияние возврата с резерва
(`merge_return`, `_return`) — операцией договора над телом слияния
(`merge/reserve.py`), в типах договора. Чтения маркеров восстановления, ротация
каталога копий, снимок базы и запуск восстановления — и без экземпляра: прежний
слой зовёт их с класса.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Final

from awgbot.agent.backups import _archive, _crypto, _events, _inspect, _restore, _return, _slots, _wait
from awgbot.agent.backups._archive import Extra
from awgbot.agent.backups._crypto import BackupKeyMissing
from awgbot.agent.backups._events import Month
from awgbot.agent.backups._ports import Files, Host, Ports
from awgbot.agent.backups._slots import BackupBusy, Caption
from awgbot.agent.backups._wait import Back, Late
from awgbot.agent.backups.model import DbPath, MergeMark, MergeReport
from awgbot.agent.backups.store import Store
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel

__all__ = ["Back", "BackupBusy", "BackupKeyMissing", "Backups", "Caption", "Late", "Month", "Ports"]


class Backups:
    def __init__(self, kernel: Kernel, *, clock: Clock, ports: Ports) -> None:
        self.store: Final = Store(kernel)
        self.clock: Final = clock
        self.p: Final = ports
        self.live: Final = ports.live

    # ── секрет шифрования ────────────────────────────────────────────────────
    def enc_kwargs(self) -> dict[str, Any] | None:
        return _crypto.enc_kwargs(self)

    def encryption_enabled(self) -> bool:
        return _crypto.encryption_enabled(self)

    def encryption_mode(self) -> str:
        return _crypto.encryption_mode(self)

    def phrase_set(self, phrase: str) -> None:
        _crypto.phrase_set(self, phrase)

    # ── состав и сборка копии ────────────────────────────────────────────────
    def extra(self) -> Extra:
        return _archive.extra(self)

    def archive(self, extra: Extra | None = None) -> tuple[bytes, bool]:
        return _archive.archive(self, extra)

    def build_archive(self, extra: Extra | None = None) -> bytes:
        return _archive.archive(self, extra)[0]

    def write_archive(self, tag: str, extra: Extra | None = None) -> list[str]:
        return _archive.write_archive(self, tag, extra)

    def make(self) -> list[str]:
        return _events.make(self)

    # ── копия из чата: осмотр, вопрос, запуск ────────────────────────────────
    def inspect(self, blob: bytes, filename: str = "") -> dict[str, Any]:
        return _inspect.inspect(self, blob, filename)

    def stash(self, fp: str, blob: bytes, plan: dict[str, Any] | None, created_at: str) -> None:
        _restore.stash(self, fp, blob, plan, created_at)

    def stashed(self, fp: str) -> dict[str, Any] | None:
        return _restore.stashed(self, fp)

    def restore_drop(self, fp: str) -> None:
        _restore.drop(self, fp)

    def prepare_file(self, blob: bytes, plan: dict[str, Any] | None = None) -> str:
        return _restore.prepare_file(self, blob, plan)

    def prepare_release(self, plan: dict[str, Any] | None) -> str:
        return _restore.prepare_release(self, plan)

    def restore_done(self) -> Any:
        return _restore.done_pop(self.p.files, self.p.setup.data_dir())

    # ── почта, месячная копия, копия по событию ──────────────────────────────
    def channel(self) -> str:
        return _events.channel(self)

    def email_send(self, paths: list[str], subject: str, body: str) -> None:
        _events.email_send(self, paths, subject, body)

    def month(self) -> Month:
        return _events.month(self)

    def month_done(self, ym: str) -> None:
        _events.month_done(self, ym)

    def nokey_noticed(self) -> str:
        return _events.nokey_noticed(self)

    def nokey_noted(self, ym: str) -> None:
        _events.nokey_noted(self, ym)

    def event_mark(self, kind: str, slot: int | None = None) -> None:
        _events.event_mark(self, kind, slot)

    def event_take(self) -> dict[str, Any] | None:
        return _events.event_take(self)

    def event_done(self, at: str) -> None:
        _events.event_done(self, at)

    def event_paths(self, due: dict[str, Any]) -> list[str]:
        return _events.event_paths(self, due)

    def event_covered(self, made_at: str) -> None:
        _events.event_covered(self, made_at)

    # ── шлюзы глазами копии ──────────────────────────────────────────────────
    def rekey_busy(self) -> BackupBusy | None:
        return _slots.rekey_busy(self)

    def caption(self, due: dict[str, Any] | None = None) -> Caption:
        return _slots.caption(self, due)

    def slot_states(self) -> list[tuple[Any, ...]]:
        return _slots.slot_states(self)

    # ── после восстановления: ждём шлюзы ─────────────────────────────────────
    def restore_wait_start(self, report: dict[str, Any]) -> list[Back]:
        return _wait.start(self, report)

    def restore_wait(self) -> dict[str, Any]:
        return _wait.wait(self)

    def restore_wait_hello(self, slot: int) -> Back | None:
        return _wait.hello(self, slot)

    def restore_wait_tick(self) -> Late | None:
        return _wait.tick(self)

    # ── слияние возврата с резерва ───────────────────────────────────────────
    def merge_return(self, cur: DbPath, base: DbPath, rep: DbPath, no_delete: bool,
                     mark: MergeMark | None = None) -> MergeReport:
        return _return.merge_return(cur, base, rep, no_delete, mark)

    # ── без экземпляра ───────────────────────────────────────────────────────
    @staticmethod
    def role() -> str:
        return _archive.role()

    @staticmethod
    def db_snapshot(path: str | Path, snap_prefix: str) -> bytes | None:
        return _archive.db_snapshot_bytes(path, snap_prefix)

    @staticmethod
    def rotate(files: Files, backup_dir: Path) -> None:
        _archive.rotate(files, backup_dir)

    @staticmethod
    def stash_dir(backup_dir: Path) -> Path:
        return _restore.stash_dir(backup_dir)

    @staticmethod
    def launch(host: Host, base_dir: Path, path: str, release: str = "") -> None:
        _restore.launch(host, base_dir, path, release)

    @staticmethod
    def done_pending(files: Files, data_dir: Path) -> bool:
        return _restore.done_pending(files, data_dir)

    @staticmethod
    def failed_pop(files: Files, data_dir: Path) -> dict[str, Any]:
        return _restore.failed_pop(files, data_dir)

    @staticmethod
    def done_pop(files: Files, data_dir: Path) -> Any:
        return _restore.done_pop(files, data_dir)
