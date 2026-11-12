"""
agentports_updates_self.py — порты модуля своей установки агента
(`agent/updates/self/`) над прежним слоем.

Каждая операция зовёт прежний метод `services` или функцию фасада по имени в
момент вызова: тесты подменяют методы на экземпляре и подклассом (`update_next`,
`update_scan`, `update_block_reason`, `updates_muted`, `_generation_ceiling`,
`migration_running`, `apply_update` соседей, `fleet_gateway_versions` на классе),
имена пакета выпусков (`updates.next_release`, `updates.download_asset`,
`updates.apply`, `updates.release_body`, `updates.list_releases` — через него),
метки (`marks.*`), поколение (`awglock.*`), настройки (`settings.*`) и клиента
службы хоста (`coreclient.*`) — подмена доходит до модуля. Где прежний код
спрашивал `hasattr`/`callable(getattr(…))` о соседе, порт отвечает «нет»,
если соседа у роли нет. База — та, что у экземпляра сейчас.

Модуль у экземпляра один (`module`): прежние методы зовут его, сборка агента
собирает свой над теми же портами, и память процесса у них общая (`live`).
Такт набора на старте (`fleet`: разбор отката сервера сторожем) — модулем набора
сборки агента этого экземпляра, в момент вызова; у роли без набора (шлюз) порта нет.
"""
from __future__ import annotations

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.updates.self.ops import DEFAULT_NOTE, Live, Ports, SelfUpdate, SettingsWriteFailed
from awgbot.common import config


class _GitHub:
    """Пакет выпусков прежнего пути — имя в момент вызова."""

    def next_release(self, **kw):
        from awgbot.infra import updates
        return updates.next_release(**kw)

    def download_asset(self, release):
        from awgbot.infra import updates
        return updates.download_asset(release)

    def release_body(self, tag: str) -> str:
        from awgbot.infra import updates
        return updates.release_body(tag)

    def skipped(self, installed, releases):
        from awgbot.infra import updates
        return updates.skipped(installed, releases)

    def apply(self, blob, *, hold, sha256, sig) -> None:
        from awgbot.infra import updates
        updates.apply(blob, hold=hold, sha256=sha256, sig=sig)

    def restart_service(self) -> None:
        from awgbot.infra import updates
        updates.restart_service()

    def prev_sweep(self):
        from awgbot.infra import updates
        return updates.prev_sweep()


GITHUB = _GitHub()


class _Marks:
    def __init__(self, services) -> None:
        self._s = services

    def adopt_installed_digest(self) -> bool:
        from awgbot.domain.selfupdate.marks import adopt_installed_digest
        return adopt_installed_digest(self._s.db)

    def adopt_release_digest(self, version: str, sha256) -> bool:
        from awgbot.domain.selfupdate.marks import adopt_release_digest
        return adopt_release_digest(self._s.db, version, sha256)

    def mark_alive(self, reason: str) -> bool:
        from awgbot.domain.selfupdate import marks
        return marks.mark_alive(reason)


class _Generation:
    def target_generation(self) -> int:
        from awgbot.infra import awglock
        return awglock.target_generation()

    def blocks_update(self, release_generation: int, migration_running: bool) -> bool:
        from awgbot.infra import awglock
        return awglock.blocks_update(release_generation, migration_running)


class _Settings:
    def get(self, key, default=None):
        from awgbot.common import settings
        return settings.get(key, default)

    def set_value(self, key, value) -> None:
        from awgbot.common import settings
        try:
            settings.set_value(key, value)
        except settings.SettingsWriteError as e:
            raise SettingsWriteFailed(str(e)) from e


class _Conf:
    def installed(self) -> str:
        return config.INSTALLED_VERSION

    def guest(self) -> bool:
        return bool(config.GUEST)


class _Reserve:
    def __init__(self, services) -> None:
        self._s = services

    def refuse_if_away(self) -> None:
        if hasattr(self._s, "reserve_refuse_if_away"):
            self._s.reserve_refuse_if_away()

    def refuse_if_waiting(self) -> None:
        if hasattr(self._s, "reserve_refuse_update_if_waiting"):
            self._s.reserve_refuse_update_if_waiting()

    def pause_sync(self) -> None:
        if hasattr(self._s, "reserve_quorum_pause_sync"):
            self._s.reserve_quorum_pause_sync()

    def away(self) -> bool:
        return bool(self._s.reserve_away()) if hasattr(self._s, "reserve_away") else False

    def tail_blocks(self) -> bool:
        return bool(self._s.reserve_tail_blocks()) if hasattr(self._s, "reserve_tail_blocks") else False

    def peer(self) -> str:
        return str(self._s.reserve_peer_name() or "") if hasattr(self._s, "reserve_peer_name") else ""


class _Hooks:
    def __init__(self, services) -> None:
        self._s = services

    def update_next(self):
        return self._s.update_next()

    def update_scan(self):
        return self._s.update_scan()

    def update_block_reason(self, release) -> str:
        return self._s.update_block_reason(release)

    def updates_muted(self) -> bool:
        return self._s.updates_muted()

    def generation_ceiling(self):
        return self._s._generation_ceiling()

    def migration_running(self) -> bool:
        return self._s.migration_running()

    def scan_failed(self) -> bool:
        return getattr(self._s, "update_scan_failed", False)

    def scan_failed_set(self, failed: bool) -> None:
        self._s.update_scan_failed = failed

    def gated(self) -> bool:
        return callable(getattr(self._s, "fleet_pick", None))

    def fleet_pick(self, installed, releases, ceiling):
        return self._s.fleet_pick(installed, releases, ceiling)

    def fleet_gateway_versions(self):
        agents = getattr(self._s, "fleet_gateway_versions", None)
        return agents() if callable(agents) else ()

    def fleet_release(self) -> str:
        return self._s.fleet_release() if callable(getattr(self._s, "fleet_release", None)) else ""

    def fleet_run(self) -> dict:
        return self._s.fleet_run() if callable(getattr(self._s, "fleet_run", None)) else {}

    def fleet_target(self):
        return self._s.fleet_target() if callable(getattr(self._s, "fleet_target", None)) else None

    def applied_note(self, pending: str, ok: bool):
        alt = getattr(self._s, "update_applied_note", None)
        return alt(pending, ok) if callable(alt) else DEFAULT_NOTE


class _FleetStart:
    def __init__(self, services) -> None:
        self._s = services

    def on_start(self):
        return self._s.agent.fleet.on_start()


def live(services) -> Live:
    """Память процесса экземпляра `services` — одна, сколько бы раз модуль ни собрался."""
    return services.__dict__.setdefault("_update_self_live", Live())


def ports(services) -> Ports:
    from awgbot.infra.updates.install import CORE
    return Ports(db=lambda: services.db, github=GITHUB, core=CORE, marks=_Marks(services), generation=_Generation(),
                 settings=_Settings(), conf=_Conf(), reserve=_Reserve(services), hooks=_Hooks(services),
                 live=live(services),
                 fleet=_FleetStart(services) if callable(getattr(services, "fleet_on_start", None)) else None)


def clock() -> Clock:
    """Часы прежнего слоя: помощник времени — при каждом обращении (подмена `timeutil.now` доходит)."""
    from awgbot.util import timeutil
    return Clock(now=lambda: timeutil.now())


def module(services) -> SelfUpdate:
    """Модуль своей установки экземпляра `services` — собирается при первом обращении."""
    got = services.__dict__.get("_update_self")
    if got is None:
        got = services.__dict__.setdefault("_update_self", SelfUpdate(clock=clock(), ports=ports(services)))
    return got
