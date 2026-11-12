"""Стенд модуля своей установки агента (`agent/updates/self`) на подставных портах.

Состояние — настоящее ядро агента во временном каталоге (модуль пишет его своим
хранилищем); `db.data` — те же ключи словарём для проверок и подготовки. Пакет
выпусков, служба хоста, метки, поколение, настройки, резерв и шаги прежнего слоя —
записывающие подставки с управляемыми ответами. Журнал вызовов `calls` — общий на
все порты: по нему видно порядок.
"""
from __future__ import annotations

import shutil
import tempfile
import weakref
from collections.abc import Iterator, MutableMapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from awgbot.agent.kernel import state, tables
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.updates.github.release import Release, UpdateError, parse_version
from awgbot.agent.updates.self._common import DEFAULT_NOTE, Live
from awgbot.agent.updates.self.ops import Ports, SelfUpdate
from awgbot.core.update.model import Accepted, PrevData
from awgbot.proto.errors import RemoteError

SHA = "ab" * 32
INSTALLED = "4.9.0"


def rel(tag: str, *, gen: int = 0, sha: str | None = SHA, meta_bad: str = "", meta: bool = True) -> Release:
    m = {"schema": 1, "version": tag.lstrip("v"), "awg_gen": gen, "roles": {"main": {"requires": "1.0.0"}}}
    return Release(tag=tag, version=parse_version(tag), body=f"notes {tag}", asset_url=f"https://example.org/{tag}",
                   sha256=sha, sig_url=None, meta=None if (meta_bad or not meta) else m, meta_bad=meta_bad)


class _Keys(MutableMapping[str, str]):
    """Ключи состояния в ядре — словарём: чтение и запись мимо модуля, для проверок."""

    def __init__(self, kernel: Kernel) -> None:
        self._kernel = kernel

    def __getitem__(self, key: str) -> str:
        got = state.get(self._kernel.conn(), key)
        if got is None:
            raise KeyError(key)
        return got

    def __setitem__(self, key: str, value: str) -> None:
        with self._kernel.tx() as cur:
            state.put(cur, key, value)

    def __delitem__(self, key: str) -> None:
        if key not in self:
            raise KeyError(key)
        with self._kernel.tx() as cur:
            state.delete(cur, key)

    def __iter__(self) -> Iterator[str]:
        return iter(state.all_keys(self._kernel.conn()))

    def __len__(self) -> int:
        return len(state.all_keys(self._kernel.conn()))


class KernelDb:
    """Ядро стенда во временном каталоге; `data` — его ключи словарём."""

    def __init__(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="selfupd-"))
        self.kernel = Kernel(self.dir / "state.db", busy_timeout_ms=50)
        with self.kernel.tx(immediate=True):
            tables.ensure_state(self.kernel.conn())
        self.data = _Keys(self.kernel)
        weakref.finalize(self, _drop, self.kernel, self.dir)


def _drop(kernel: Kernel, where: Path) -> None:
    kernel.close()
    shutil.rmtree(where, ignore_errors=True)


class Blob(bytes):
    sig: bytes = b""


@dataclass
class Stand:
    calls: list[tuple] = field(default_factory=list)
    db: KernelDb = field(default_factory=KernelDb)
    live: Live = field(default_factory=Live)
    installed: str = INSTALLED
    guest: bool = False
    target: Release | None = None             # ответ next_release
    github_down: bool = False
    download_fails: bool = False
    install_refusal: RemoteError | None = None
    unit_refusal: RemoteError | None = None
    sweep_answer: PrevData | Exception = field(default_factory=lambda: PrevData(state="none", version="", until=0))
    body: str = "changes"
    migration: bool | None = None             # None — роли без переезда
    target_generation: int = 1
    away: str = ""                            # "" | "away" | "hosting"
    waiting: str = ""                         # "" | "tail" | "journal"
    note: object = DEFAULT_NOTE
    fleet_target: Release | None = None
    fleet_run: dict = field(default_factory=dict)
    muted_hook: Callable[[], bool] | None = None
    settings: dict = field(default_factory=dict)
    alive_answer: bool = True
    first_failed: str | None = None
    scan_failed: bool = False
    fleet: Any = None

    def ports(self) -> Ports:
        st = self
        mod: list[SelfUpdate] = []

        class GitHub:
            def next_release(self, **kw):
                st.calls.append(("next_release", tuple(sorted(kw))))
                if st.github_down:
                    raise UpdateError("down")
                decide = kw.get("decide")
                inst = parse_version(st.installed)
                if decide is not None and st.target is not None:
                    return decide(inst, [st.target], "main", kw.get("max_generation"))
                return st.target

            def download_asset(self, release):
                st.calls.append(("download", release.tag))
                if st.download_fails:
                    raise UpdateError("sha")
                return Blob(b"DUMMY")

            def release_body(self, tag):
                st.calls.append(("release_body", tag))
                return st.body

            def skipped(self, installed, releases):
                return [r for r in releases if not r.usable()]

            def apply(self, blob, *, hold, sha256, sig):
                st.calls.append(("apply", hold, sha256))

            def restart_service(self):
                st.calls.append(("restart_service",))

            def prev_sweep(self):
                st.calls.append(("prev_sweep",))
                if isinstance(st.sweep_answer, Exception):
                    raise st.sweep_answer
                return st.sweep_answer

        class Update:
            def apply(self, fd, sig, hold, sha256):
                st.calls.append(("core.apply", hold, sha256))
                if st.install_refusal is not None:
                    raise st.install_refusal
                return Accepted(version="9.9.9", sha256=sha256, signed=True)

        class Unit:
            def restart(self, name):
                st.calls.append(("core.restart", name))
                if st.unit_refusal is not None:
                    raise st.unit_refusal

        class Core:
            def guest(self):
                return st.guest

            def update(self):
                return Update()

            def unit(self):
                return Unit()

        class Marks:
            def adopt_installed_digest(self, db):
                st.calls.append(("adopt_installed_digest",))
                return True

            def adopt_release_digest(self, db, version, sha256):
                st.calls.append(("adopt_release_digest", version, sha256))
                return True

            def mark_alive(self, reason):
                st.calls.append(("mark_alive", reason))
                return st.alive_answer

            def first_failed_take(self):
                got, st.first_failed = st.first_failed, None
                return got

        class Generation:
            def target_generation(self):
                return st.target_generation

            def blocks_update(self, release_generation, running):
                return bool(running and release_generation and release_generation > st.target_generation)

        class Settings:
            def get(self, key, default=None):
                return st.settings.get(key, default)

            def set_value(self, key, value):
                st.settings[key] = value

        class Conf:
            def installed(self):
                return st.installed

            def guest(self):
                return st.guest

        class Reserve:
            def refuse_if_away(self):
                st.calls.append(("refuse_if_away",))
                if st.away:
                    raise ServiceError("DUMMY")

            def refuse_if_waiting(self):
                st.calls.append(("refuse_if_waiting",))
                if st.waiting:
                    raise ServiceError("DUMMY")

            def pause_sync(self):
                st.calls.append(("pause_sync",))

            def away(self):
                return st.away == "away"

            def tail_blocks(self):
                return st.waiting == "tail"

            def peer(self):
                return "B"

        class Hooks:
            def update_next(self):
                return mod[0].next()

            def update_scan(self):
                return mod[0].scan()

            def updates_muted(self):
                return st.muted_hook() if st.muted_hook is not None else mod[0].muted()

            def generation_ceiling(self):
                return mod[0].generation_ceiling()

            def migration_running(self):
                if st.migration is None:
                    raise AttributeError("migration_running")
                return st.migration

            def scan_failed(self):
                return st.scan_failed

            def scan_failed_set(self, failed):
                st.scan_failed = failed

            def gated(self):
                return True

            def fleet_pick(self, installed, releases, ceiling):
                return next((r for r in releases if r.version > installed), None)

            def fleet_gateway_versions(self):
                return ()

            def fleet_release(self):
                return ""

            def fleet_run(self):
                return st.fleet_run

            def fleet_target(self):
                return st.fleet_target

            def applied_note(self, pending, ok):
                st.calls.append(("applied_note", pending, ok))
                return st.note

        ports = Ports(github=GitHub(), core=Core(), marks=Marks(), generation=Generation(),
                      settings=Settings(), conf=Conf(), reserve=Reserve(), hooks=Hooks(), live=st.live,
                      fleet=st.fleet)
        # шаги прежнего слоя зовут тот модуль, который их получил
        mod.append(SelfUpdate(st.kernel, clock=Clock(), ports=ports))
        self._mod = mod
        return ports

    @property
    def kernel(self) -> Kernel:
        return self.db.kernel

    def built(self) -> SelfUpdate:
        """Модуль над подставными портами; шаги прежнего слоя (`Hooks`) зовут его же."""
        self.ports()
        return self._mod[0]

    def names(self) -> list[str]:
        return [c[0] for c in self.calls]
