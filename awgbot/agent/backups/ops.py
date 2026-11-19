"""ops.py — исполнитель договора модуля backups.

Тела — частями пакета: копия и доставка — `_copy`, архив — `_archive`, осмотр присланной — `_inspect`,
отложенная копия и запуск восстановления — `_restore`, слияние возврата — `merge`. Публичных методов вне
`Api` нет; такты зовут закрытые `_monthly`, `_catchup`, `_event`, `_wait`, `_sweep`, действия «после
доставки» — `_acked`, `_missed_told`, исполнение порта слотов (`serves.Rider`) — `_relay`.
"""
from __future__ import annotations

import logging
import os
from fnmatch import fnmatchcase
from typing import Final

from awgbot.agent.backups import _archive, _copy, _crypto, _inspect, _mail, _restore, _slots, _wait, merge
from awgbot.agent.backups._ctx import Ctx
from awgbot.agent.backups._relay import Relay
from awgbot.agent.backups.model import (NO_FILE, PHRASE_MIN, SHORT, BackupsState, CopyName, DbPath, Episode, FileName,
                                        Fingerprint, Inspection, Made, MergeReport, Phrase, RestoreReady)
from awgbot.agent.backups.store import EVENT, MONTH, PHRASE
from awgbot.agent.kernel.events import Row
from awgbot.proto.types import Fd, Moment

log = logging.getLogger("awgbot.agent.backups")


class Backups:
    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx
        self._relay: Final = Relay(ctx, ctx.monotonic)

    # ── раздел копий ─────────────────────────────────────────────────────────
    def state(self) -> BackupsState:
        ctx = self._ctx
        slots = ctx.slots.list()
        due = ctx.store.get_json(EVENT)
        at = str(due.get("at") or "")
        return BackupsState(encryption=bool(ctx.store.get(PHRASE)), channel=_mail.channel(ctx),
                            has_slots=bool(slots), last_month=ctx.store.get(MONTH)[:7],
                            slots=_slots.rows(ctx, slots), busy=_slots.busy(ctx),
                            event_at=Moment(at) if at else None)

    def open(self, name: CopyName) -> Fd:
        """Только имя копии из каталога копий: путь, скрытый файл и чужое имя — «нет файла»; файл берётся
        из перечня каталога, а не по пути из имени."""
        folder = self._ctx.paths.copies
        if os.path.basename(name) != name or not fnmatchcase(name, _archive.PATTERN):
            _restore.failed(NO_FILE)
        path = folder / name
        if path not in _archive.copies(folder):
            _restore.failed(NO_FILE)
        try:
            return Fd(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC))
        except OSError:
            _restore.failed(NO_FILE)

    # ── действия администратора ──────────────────────────────────────────────
    def phrase_set(self, phrase: Phrase) -> None:
        got = _crypto.normalized(phrase)
        if len(got) < PHRASE_MIN:
            _restore.failed(SHORT)
        self._ctx.store.put(PHRASE, got)

    def make(self) -> Made:
        return _copy.make(self._ctx)

    def delivered(self, made_at: Moment, refused: bool = False) -> None:
        _copy.delivered(self._ctx, made_at, refused)

    def inspect(self, blob: Fd, filename: FileName = "") -> Inspection:
        return _inspect.inspect(self._ctx, blob, filename)

    def restore_ready(self, fp: Fingerprint) -> RestoreReady:
        return _restore.ready(self._ctx, fp)

    def restore(self, fp: Fingerprint) -> None:
        _restore.restore(self._ctx, fp)

    def restore_drop(self, fp: Fingerprint) -> None:
        _restore.drop(self._ctx, fp)

    # ── резерву ──────────────────────────────────────────────────────────────
    def merge_return(self, cur: DbPath, base: DbPath, rep: DbPath, no_delete: bool,
                     episode: Episode | None = None) -> MergeReport:
        return merge.merge_return(self._ctx, cur, base, rep, no_delete, episode)

    def merged(self) -> Episode | None:
        return merge.merged(self._ctx)

    def merged_forget(self) -> None:
        merge.merged_forget(self._ctx)

    # ── такты, действия «после доставки», порт слотов ────────────────────────
    def _monthly(self) -> None:
        _copy.monthly(self._ctx, catchup=False)

    def _catchup(self) -> None:
        _copy.monthly(self._ctx, catchup=True)

    def _event(self) -> None:
        _copy.event_tick(self._ctx)

    def _wait(self) -> None:
        _wait.tick(self._ctx)

    def _sweep(self) -> None:
        _restore.sweep(self._ctx)

    def _acked(self, row: Row, refused: bool) -> None:
        at = row.fields.get("at")
        if isinstance(at, str) and at:
            _copy.delivered(self._ctx, at, refused)

    def _missed_told(self, row: Row) -> None:
        month = row.fields.get("month")
        if isinstance(month, str) and month:
            _copy.missed_told(self._ctx, month)


__all__ = ["Backups"]
