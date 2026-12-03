"""ops.py — исполнитель договора модуля migration (`api.Api`).

Тела — функциями по частям (`_state`, `_start`, `_report`, `_watch`, `_exits`, `_promote`); здесь — операции
договора и закрытые методы, которые зовут исполнения портов нижних (`serves.py`), такты и шаги старта этой же
сборки. Публичных методов вне `Api` нет.
"""
from __future__ import annotations

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.devices.model import Relocating
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.migration import _auto, _exits, _promote, _report, _start, _state, _watch
from awgbot.agent.migration._ctx import Ctx
from awgbot.agent.migration._view import failed, window, window_name
from awgbot.agent.migration.jobs import PREPARE_JOB
from awgbot.agent.migration.model import (NOT_PREPARED, PEER, PREPARE_AGAIN_S, DeviceName, DeviceRow, Finished, FinishPreview,
                                          Generation, MigrationState, Orphan, Overview, Prepared, PreparePreview,
                                          ProfileProgress, Progress, Started, StartPreview)
from awgbot.proto.errors import ApiError
from awgbot.proto.types import IfName, Moment, Port


class Migration:
    def __init__(self, ctx: Ctx) -> None:
        self._c = ctx

    # ── состояние и обзор ────────────────────────────────────────────────────
    def state(self) -> MigrationState:
        return _state.state(self._c)

    def progress(self) -> Progress:
        return _report.progress(self._c)

    def pending(self) -> list[DeviceName]:
        return _report.pending(self._c)

    def overview(self) -> Overview:
        return _report.overview(self._c)

    def profile_devices(self, profile: ProfileId) -> list[DeviceRow]:
        return _report.profile_devices(self._c, int(profile))

    def profile_progress(self, profile: ProfileId) -> ProfileProgress:
        return _report.profile_progress(self._c, int(profile))

    def start_preview(self) -> StartPreview:
        return _start.start_preview(self._c)

    def finish_preview(self) -> FinishPreview:
        return _exits.finish_preview(self._c)

    def moved_devices(self) -> list[DeviceId]:
        return _report.moved_devices(self._c)

    def orphans(self) -> list[Orphan]:
        return _exits.orphans(self._c)

    def generation(self) -> Generation:
        return _state.generation(self._c)

    def prepare_preview(self, port: Port | None = None) -> PreparePreview:
        return _state.prepare_preview(self._c, port)

    # ── действия администратора ──────────────────────────────────────────────
    def prepare(self, port: Port | None, subnet_prefix: str) -> Prepared:
        try:
            return _state.prepare(self._c, port, subnet_prefix)
        except (ApiError, HostRefused):
            if self._c.store.prep()[0]:         # начатое досверит такт, а не следующее нажатие
                self._c.timer.after(PREPARE_JOB, PREPARE_AGAIN_S)
            raise

    def start(self) -> Started:
        return _start.start(self._c)

    def cancel(self) -> int:
        return _exits.cancel(self._c)

    def finish(self) -> Finished:
        return _exits.finish(self._c)

    def dedup_twins(self) -> int:
        return _start.dedup_twins(self._c)

    # ── исполнениям портов нижних (`serves.py`) ──────────────────────────────
    def _relocating(self) -> Relocating:
        on = _state.running(self._c)
        return Relocating(open=on, show_new=on, restart_pending=bool(self._c.store.restart()))

    def _twin(self, device: DeviceId) -> DeviceId:
        """Двойник новому устройству окна (есть — он). Отказ — кодом переезда: окна нет — `not_prepared`,
        двойник не встал — `peer` с отказом соседа."""
        win = window(self._c)
        if win is None:
            raise failed(NOT_PREPARED)
        try:
            return _start.birth(self._c, int(device), win)
        except HostRefused as e:
            r = e.refusal
            raise failed(PEER, op=r.op, code=r.code, cause=r.why, detail=r.detail) from None
        except ApiError as e:
            raise failed(PEER, code=e.name, cause=e.data.get("why") or "") from None

    def _restart_pending(self) -> bool:
        return bool(self._c.store.restart())

    def _protocol_id(self, iface: IfName) -> str | None:
        """Пиры интерфейса окна — на идентификаторе протокола поставки (старые ссылки остаются со старым: он
        вморожен в каждую выданную); интерфейс, ставший основным, до перезапуска — тоже."""
        win = window_name(self._c)                      # сборке конфига нужно только имя окна
        promoted = self._c.store.restart()
        if (win is not None and str(iface) == win) or (promoted and str(iface) == promoted):
            return _state.supply(self._c).protocol_id or None
        return None

    # ── тактам и шагам старта этой сборки ────────────────────────────────────
    def _watch_tick(self) -> None:
        _promote.retire_old(self._c)
        _watch.tick(self._c)

    def _restart_tick(self) -> None:
        _promote.restart_tick(self._c)

    def _prepare_tick(self) -> Moment | None:
        return _auto.tick(self._c)

    def _after_restart(self) -> None:
        _promote.after_restart(self._c)

    def _needed(self) -> None:
        _promote.needed(self._c)


__all__ = ["Migration"]
