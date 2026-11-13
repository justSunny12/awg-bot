"""ops.py — резервные копии сервера AWG: исполнитель частей модуля.

Тела — функциями по частям (`_crypto`, `_archive`, `_inspect`, `_restore`,
`_events`, `_slots`, `_wait`); здесь — исполнитель с прежними именами без
приставки области для прежнего слоя. Ответы — прежние объекты; уведомления и
подпись копии — фактами (кто вышел на связь, кто не вышел, что сказать в
подписи), тексты строит прежний слой. Чтения маркеров восстановления, ротация
каталога копий, снимок базы и запуск восстановления — и без экземпляра: прежний
слой зовёт их с класса.

Операции договора (`api.py`) — здесь же, тонкими обёртками: перевод ответа тел
в типы договора и отказов в `failed{why}` — `_contract` и `_spy`, операции,
которым в телах нет прямого соответствия, собраны из тел в `_flows` и `_ticks`,
слияние возврата с резерва — `_return`. Где имя операции договора совпало с
прежним методом, прежний метод для прежнего слоя — под закрытым именем
(`_phrase_put`, `_make_paths`, `_inspect_dict`, `_unstash`, `_wait_start`,
`_wait_hello`, `_wait_tick`); `event_mark` у обоих один.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Final

from awgbot.agent.backups import (_archive, _crypto, _events, _flows, _inspect, _ready, _restore, _return, _slots,
                                  _ticks, _wait)
from awgbot.agent.backups._archive import Extra
from awgbot.agent.backups._crypto import BackupKeyMissing
from awgbot.agent.backups._events import Month
from awgbot.agent.backups._ports import Files, Host, Ports
from awgbot.agent.backups._slots import BackupBusy, Caption
from awgbot.agent.backups._wait import Back, Late
from awgbot.agent.backups.api import MailTo
from awgbot.agent.backups.model import (BackupsState, CopyFact, CopyName, DbPath, EventKind, FileName, Fingerprint,
                                        Inspection, Made, MarkAt, MergeMark, MergeReport, Phrase, Prepared,
                                        RestoreDone, RestoreMerge, RestoreReady, WaitFact)
from awgbot.agent.backups.model import Month as MonthYM
from awgbot.agent.backups.store import Store
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.kernel.events import Emitter, LogEmitter
from awgbot.agent.slots.model import SlotId
from awgbot.proto.types import Fd, Moment

__all__ = ["Back", "BackupBusy", "BackupKeyMissing", "Backups", "Caption", "Late", "Month", "Ports"]


class Backups:
    def __init__(self, kernel: Kernel, *, clock: Clock, ports: Ports, events: Emitter | None = None) -> None:
        self.kernel: Final = kernel
        self.store: Final = Store(kernel)
        self.clock: Final = clock
        self.p: Final = ports
        self.live: Final = ports.live
        self.events: Final[Emitter] = events if events is not None else LogEmitter()

    # ── секрет шифрования ────────────────────────────────────────────────────
    def enc_kwargs(self) -> dict[str, Any] | None:
        return _crypto.enc_kwargs(self)

    def encryption_enabled(self) -> bool:
        return _crypto.encryption_enabled(self)

    def encryption_mode(self) -> str:
        return _crypto.encryption_mode(self)

    def _phrase_put(self, phrase: str) -> None:
        """Прежнему слою: короткая фраза — `ValueError`."""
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

    def _make_paths(self) -> list[str]:
        """Прежнему слою: пути копии; без фразы — `BackupKeyMissing`."""
        return _events.make(self)

    # ── копия из чата: осмотр, вопрос, запуск ────────────────────────────────
    def _inspect_dict(self, blob: bytes, filename: str = "") -> dict[str, Any]:
        """Прежнему слою: {ok, created_at, plan, error} — отказ словами; пара
        занята пользователями — отказ словами резерва до расшифровки."""
        try:
            _restore.refuse_busy(self)
        except ServiceError as e:
            return {"ok": False, "error": str(e)}
        return _inspect.inspect(self, blob, filename)

    def stash(self, fp: str, blob: bytes, plan: dict[str, Any] | None, created_at: str) -> None:
        _restore.stash(self, fp, blob, plan, created_at)

    def stashed(self, fp: str) -> dict[str, Any] | None:
        return _restore.stashed(self, fp)

    def _unstash(self, fp: str) -> None:
        _restore.drop(self, fp)

    def prepare_file(self, blob: bytes, plan: dict[str, Any] | None = None) -> str:
        return _restore.prepare_file(self, blob, plan)

    def prepare_release(self, plan: dict[str, Any] | None) -> str:
        """Прежнему слою — первый шаг подготовки после «♻️ Восстановить»: пара
        занята пользователями — `ServiceError` словами резерва, до скачивания."""
        _restore.refuse_busy(self)
        return _restore.prepare_release(self, plan)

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

    def event_mark(self, kind: EventKind, slot: SlotId | None = None) -> None:
        """И операция договора, и прежнему слою: ответ и поведение одни."""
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
    def _wait_start(self, report: dict[str, Any]) -> list[Back]:
        return _wait.start(self, report)

    def restore_wait(self) -> dict[str, Any]:
        return _wait.wait(self)

    def _wait_hello(self, slot: int) -> Back | None:
        return _wait.hello(self, slot)

    def _wait_tick(self) -> Late | None:
        return _wait.tick(self)

    # ── операции договора ────────────────────────────────────────────────────
    def state(self) -> BackupsState:
        return _flows.state(self)

    def open(self, name: CopyName) -> Fd:
        return _flows.open_copy(self, name)

    def phrase_set(self, phrase: Phrase) -> None:
        _flows.phrase_set(self, phrase)

    def make(self) -> Made:
        return _flows.make(self)

    def mail(self, made_at: Moment, names: list[CopyName]) -> MailTo:
        return _flows.mail(self, made_at, names)

    def make_delivered(self, made_at: Moment) -> None:
        _flows.make_delivered(self, made_at)

    def inspect(self, blob: Fd, filename: FileName = "") -> Inspection:
        return _flows.inspect(self, blob, filename)

    def restore_ready(self, fp: Fingerprint) -> RestoreReady:
        return _ready.restore_ready(self, fp)

    def restore_prepare(self, fp: Fingerprint) -> Prepared:
        return _flows.restore_prepare(self, fp)

    def restore_start(self, fp: Fingerprint) -> None:
        _flows.restore_start(self, fp)

    def restore_drop(self, fp: Fingerprint) -> None:
        _flows.restore_drop(self, fp)

    def restore_done(self) -> RestoreDone | None:
        return _flows.restore_done(self)

    def event_tick(self) -> list[CopyFact]:
        return _ticks.event_tick(self)

    def monthly(self, catchup: bool) -> list[CopyFact]:
        return _ticks.monthly(self, catchup)

    def copy_delivered(self, made_at: Moment, event_at: MarkAt | None = None, refused: bool = False) -> None:
        _ticks.copy_delivered(self, made_at, event_at, refused)

    def missed_told(self, month: MonthYM) -> None:
        _ticks.missed_told(self, month)

    def restore_wait_start(self, report: RestoreMerge) -> list[WaitFact]:
        return _flows.wait_start(self, report)

    def restore_wait_hello(self, slot: SlotId) -> list[WaitFact]:
        return _flows.wait_hello(self, slot)

    def restore_wait_tick(self) -> list[WaitFact]:
        return _flows.wait_tick(self)

    def merge_return(self, cur: DbPath, base: DbPath, rep: DbPath, no_delete: bool,
                     mark: MergeMark | None = None) -> MergeReport:
        return _return.merge_return(self.p.rows, cur, base, rep, no_delete, mark)

    # ── без экземпляра ───────────────────────────────────────────────────────
    @staticmethod
    def role() -> str:
        return _archive.role()

    @staticmethod
    def db_snapshot(path: str | Path) -> bytes | None:
        return _archive.db_snapshot_bytes(path)

    @staticmethod
    def rotate(files: Files, backup_dir: Path) -> None:
        _archive.rotate(files, backup_dir)

    @staticmethod
    def stash_dir(backup_dir: Path) -> Path:
        return _restore.stash_dir(backup_dir)

    @staticmethod
    def launch(host: Host, path: str, release: str = "", version: str = "") -> None:
        _restore.launch(host, path, release, version)

    @staticmethod
    def done_pending(files: Files, data_dir: Path) -> bool:
        return _restore.done_pending(files, data_dir)

    @staticmethod
    def failed_pop(files: Files, data_dir: Path) -> dict[str, Any]:
        return _restore.failed_pop(files, data_dir)

    @staticmethod
    def done_pop(files: Files, data_dir: Path) -> Any:
        return _restore.done_pop(files, data_dir)
