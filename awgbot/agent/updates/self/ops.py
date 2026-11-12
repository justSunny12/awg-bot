"""ops.py — своя установка: исполнитель частей модуля.

Тела — функциями по частям (`_cache`, `_target`, `_apply`, `install`); здесь —
исполнитель с прежними именами без приставки области для прежнего слоя (ответы
— прежние объекты, отказы — `UpdateError` и `ServiceError` прежними словами
соседей, итог после перезапуска и почему нельзя — фактами) и операции договора
своей установки в его типах (отказы — `failed{why}` кодами).

Состояние «ключ → строка» — хранилищем модуля на ядре агента (`kv`, `store.py`).
Память процесса (итог выбора в потоке вызова) — у сборки, одна на экземпляр
прежнего слоя: сколько бы раз модуль ни собрался, вторая сборка её не теряет.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Final, Optional, get_args

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.updates.github.release import Release, UpdateError
from awgbot.agent.updates.model import (AWAY, FETCH_FAILED, GENERATION, GUEST, HOSTING, WAITING, Applied,
                                        ArchiveWhy, Blocked, CheckFacts, Checked, FleetOut, MessageRef, PrevSwept,
                                        ReleaseRef, RunId, Skipped, StartFacts, Tag, Target, UpdatesState)
from awgbot.agent.updates.self import _apply, _cache, _target, install, store
from awgbot.agent.updates.self._common import DEFAULT_NOTE, Confirmed, Live, UpdatePeer
from awgbot.agent.updates.self._ports import Ports, SettingsWriteFailed
from awgbot.proto.errors import ApiError, RemoteError

__all__ = ["DEFAULT_NOTE", "Live", "Ports", "SelfUpdate", "SettingsWriteFailed"]

# такт набора на старте, когда набора в сборке нет: делать нечего
_IDLE: Final = FleetOut(send=[], server="", step=None, facts=[], live=False, final=False)
_ARCHIVE: Final = frozenset(get_args(ArchiveWhy))


def failed(why: str, **data: object) -> ApiError:
    return ApiError("failed", {"why": why, **data})


def _refusal(e: install.Refused) -> ApiError:
    """Отказ установки — кодом: гостевой экземпляр, код проверки архива службой
    хоста; прочий отказ службы хоста — её отказ своим."""
    err = e.error
    if e.why == "guest":
        return failed(GUEST)
    if e.why in ("no_sha", "write"):
        return failed(FETCH_FAILED)
    if e.why == "arg":
        return ApiError("invalid", {"detail": str(err)})
    if isinstance(err, RemoteError):
        why = err.data.get("why")
        if err.name == "denied" and why == "guest":
            return failed(GUEST)
        if err.name == "denied" and why in _ARCHIVE:
            return failed(str(why), **{k: v for k, v in err.data.items() if k != "why"})
        return ApiError(err.name, dict(err.data))
    return ApiError("internal", {"detail": str(err)})


@dataclass(frozen=True)
class _Step:
    """Выпуск для установки по договору — то, что читают скачивание и проверка поколения."""
    tag: str
    asset_url: Optional[str]
    sha256: Optional[str]
    sig_url: Optional[str]
    generation: int

    def awg_generation(self) -> int:
        return self.generation


def _target_of(rel: Any) -> Target | None:
    return None if rel is None else Target(tag=str(rel.tag), body=str(getattr(rel, "body", "") or ""))


class SelfUpdate:
    def __init__(self, kernel: Kernel, *, clock: Clock, ports: Ports) -> None:
        self.clock: Final = clock
        self.p: Final = ports
        # `store` у исполнителя — прежний метод (сохранить список выпусков), поэтому хранилище — `kv`
        self.kv: Final = store.Store(kernel)

    # ── заглушка и расписание ────────────────────────────────────────────────
    def muted(self) -> bool:
        return _apply.muted(self)

    def mute_on(self) -> None:
        _apply.mute(self)

    def mute_off(self) -> None:
        _apply.unmute(self)

    def normalize_schedule(self) -> bool:
        return _apply.normalize_schedule(self)

    # ── список выпусков, кэш, выбор ──────────────────────────────────────────
    def meta_cache(self) -> dict[str, Any]:
        return _cache.meta_cache(self)

    def store(self, releases: list[Release], cache: Any) -> None:
        _cache.store(self, releases, cache)

    def cached_releases(self, strict: bool = True) -> Optional[list[Release]]:
        return _cache.cached_releases(self, strict)

    def decide(self, installed: tuple[int, ...], releases: list[Release], role: str, ceiling: Optional[int]) -> Any:
        return _cache.decide(self, installed, releases, role, ceiling)

    def check_note(self) -> None:
        _cache.check_note(self)

    def check_recent(self) -> bool:
        return _cache.check_recent(self)

    # ── цель, проверка, уведомление ──────────────────────────────────────────
    def generation_ceiling(self) -> Optional[int]:
        return _target.generation_ceiling(self)

    def next(self) -> Optional[Release]:
        return _target.next_target(self)

    def check_pair(self) -> tuple[Any, bool]:
        return _target.check(self)

    def scan(self) -> Any:
        return _target.scan(self)

    def scan_checked(self) -> tuple[Any, bool]:
        return _target.scan_checked(self)

    def available_tag(self) -> str:
        return _target.available_tag(self)

    def to_notify(self, scanned: Any = ...) -> Any:
        return _target.to_notify(self, scanned)

    def blocked(self, release: Any = None) -> Optional[Blocked]:
        return _target.blocked(self, release)

    @staticmethod
    def gate(peers: Optional[list[UpdatePeer]] = None) -> Any:
        return _target.gate(peers)

    def skipped(self) -> list[tuple[str, str]]:
        return _target.skipped(self)

    # ── ступень, итог, перезапуск ────────────────────────────────────────────
    def adopt_installed_digest(self) -> bool:
        return self.p.marks.adopt_installed_digest(self.kv)

    def clear_pending(self) -> None:
        _apply.clear_pending(self)

    def apply_update(self, release: Any, *, hold: object = "") -> None:
        _apply.apply_update(self, release, hold=hold)

    def confirm(self) -> Optional[Confirmed]:
        return _apply.confirm(self)

    def restart_service(self) -> None:
        """Перезапуск своей службы прежним путём: отказ — `UpdateError` словами."""
        self.p.github.restart_service()

    def reports_remember(self, chat_id: int, message_id: int) -> None:
        _apply.reports_put(self, chat_id, message_id)

    def reports_take(self) -> list[tuple[Any, ...]]:
        return _apply.reports_pop(self)

    def restart_wait_set(self, chat_id: int, message_id: int) -> None:
        _apply.restart_wait_put(self, chat_id, message_id)

    def restart_wait_take(self) -> Optional[tuple[int, int]]:
        return _apply.restart_wait_pop(self)

    def restart_wait_peek(self) -> bool:
        return _apply.restart_wait_peek(self)

    # ── договор: своя установка ──────────────────────────────────────────────
    def state(self) -> UpdatesState:
        target = self.p.hooks.fleet_target()
        at = _cache.checked_at(self)
        return UpdatesState(
            available=Tag(self.available_tag()), target=Tag(target.tag if target is not None else ""),
            muted=self.muted(),
            checked=None if at is None else self.clock.moment(datetime.fromtimestamp(at, timezone.utc)),
            blocked=None if target is None else self.blocked(target), skipped=self._skipped())

    def _skipped(self) -> list[Skipped]:
        from awgbot.agent.updates.github.release import parse_version
        releases = self.cached_releases()
        installed = parse_version(self.p.conf.installed())
        if releases is None or installed is None:
            return []
        return [Skipped(tag=r.tag, why="meta_bad", detail=r.meta_bad[:300]) if r.meta_bad
                else Skipped(tag=r.tag, why="no_meta") for r in self.p.github.skipped(installed, releases)]

    def check(self) -> Checked:
        nxt, net = self.check_pair()
        return Checked(target=_target_of(nxt), failed=net)

    def mute(self, on: bool) -> None:
        if on:
            self.mute_on()
        else:
            self.mute_off()

    def restart(self) -> None:
        try:
            install.restart_service(self.p.core)
        except install.Refused as e:
            raise _refusal(e) from None

    def apply(self, target: ReleaseRef, hold: RunId = "") -> None:
        if self.p.conf.guest():
            raise failed(GUEST)
        self._refuse_host()
        step = _Step(tag=target.tag, asset_url=target.asset_url, sha256=target.sha256, sig_url=target.sig_url,
                     generation=int(target.generation))
        b = self.blocked(step)
        if b is not None:
            raise failed(GENERATION, tag=b.tag, generation=b.generation, release_generation=b.release_generation)
        try:
            _apply.install_step(self, step, hold=hold,
                                install=lambda blob, **kw: install.apply(self.p.core, blob, **kw))
        except UpdateError:
            raise failed(FETCH_FAILED) from None
        except install.Refused as e:
            raise _refusal(e) from None

    def _refuse_host(self) -> None:
        r = self.p.reserve
        try:
            r.refuse_if_away()
        except ServiceError:
            raise failed(AWAY if r.away() else HOSTING, peer=r.peer()) from None
        try:
            r.refuse_if_waiting()
        except ServiceError:
            raise failed(WAITING, wait="tail" if r.tail_blocks() else "journal", peer=r.peer()) from None

    def tick_check(self) -> CheckFacts:
        self.check_note()
        found, net = self.scan_checked()
        return CheckFacts(found=_target_of(found), failed=net, announce=_target_of(self.to_notify(found)))

    def on_start(self) -> StartFacts:
        self.adopt_installed_digest()
        got = self.confirm()
        applied = None
        if got is not None and got.note is not None:
            own = got.note is DEFAULT_NOTE
            applied = Applied(tag=Tag(got.pending), ok=got.ok, installed=Tag(self.p.conf.installed()),
                              changes=got.changes if own else "", how="own" if own else "command")
        fleet = self.p.fleet.on_start() if self.p.fleet is not None else _IDLE
        return StartFacts(applied=applied, fleet=fleet)

    def prev_sweep(self) -> PrevSwept:
        return _apply.sweep(self.p.github)

    def alive(self, reason: str) -> bool:
        return self.p.marks.mark_alive(reason)

    # ── договор: окна в чате за бота ─────────────────────────────────────────
    def reports_put(self, chat: int, message: int) -> None:
        self.reports_remember(chat, message)

    def reports_pop(self) -> list[MessageRef]:
        return [MessageRef(chat=int(c), message=int(m)) for c, m in self.reports_take()]

    def restart_wait_put(self, chat: int, message: int) -> None:
        self.restart_wait_set(chat, message)

    def restart_wait_pop(self) -> MessageRef | None:
        got = self.restart_wait_take()
        return None if got is None else MessageRef(chat=got[0], message=got[1])

