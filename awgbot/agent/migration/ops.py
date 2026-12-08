"""ops.py — исполнитель договора модуля migration (`api.Api`).

Тела — функциями по частям (`_state`, `_start`, `_report`, `_watch`, `_exits`, `_promote`); здесь — операции
договора и закрытые методы, которые зовут исполнения портов нижних (`serves.py`), такты и шаги старта этой же
сборки. Публичных методов вне `Api` нет.
"""
from __future__ import annotations

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.devices.model import Relocating
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.host.errors import host_part
from awgbot.agent.migration import _auto, _exits, _gen, _promote, _report, _start, _state, _watch
from awgbot.agent.migration._ctx import Ctx
from awgbot.agent.migration._view import failed, window
from awgbot.agent.migration.jobs import PREPARE_JOB
from awgbot.agent.migration.model import (NOT_PREPARED, PEER, PREPARE_AGAIN_S, Finished, FinishPlan, Generation, Member,
                                          MigrationState, Prepared, PreparePlan, Progress, Started, StartPlan)
from awgbot.agent.peers.model import SubnetPrefix
from awgbot.proto.errors import ApiError
from awgbot.proto.types import IfName, Moment, Port


class Migration:
    def __init__(self, ctx: Ctx) -> None:
        self._c = ctx

    # ── состояние и состав ───────────────────────────────────────────────────
    def state(self) -> MigrationState:
        return _state.state(self._c)

    def generation(self) -> Generation:
        return _state.generation(self._c)

    def progress(self, profile: ProfileId | None = None) -> Progress:
        return _report.progress(self._c, None if profile is None else int(profile))

    def members(self, profile: ProfileId | None = None) -> list[Member]:
        return _report.members(self._c, None if profile is None else int(profile))

    def orphans(self) -> list[DeviceId]:
        return list(_exits.orphans(self._c))

    def prepare_plan(self, port: Port | None = None, subnet_prefix: SubnetPrefix | None = None) -> PreparePlan:
        return _state.prepare_plan(self._c, port, subnet_prefix or "")

    def start_plan(self) -> StartPlan:
        return _start.start_plan(self._c)

    def finish_plan(self) -> FinishPlan:
        return _exits.finish_plan(self._c)

    # ── действия администратора ──────────────────────────────────────────────
    def prepare(self, port: Port | None = None, subnet_prefix: SubnetPrefix | None = None) -> Prepared:
        try:
            return _state.prepare(self._c, port, subnet_prefix or "")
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

    # ── исполнениям портов нижних (`serves.py`) ──────────────────────────────
    def _relocating(self) -> Relocating:
        on = _state.running(self._c)
        return Relocating(open=on, show_new=on, restart_pending=bool(self._c.store.restart()))

    def _twin(self, device: DeviceId) -> DeviceId:
        """Двойник новому устройству окна (есть — он). Отказ — кодом переезда: окна нет — `not_prepared`,
        двойник не встал — `peer` с отказом службы хоста (`host`) либо соседа (`refused`)."""
        win = window(self._c)
        if win is None:
            raise failed(NOT_PREPARED)
        try:
            return _start.birth(self._c, int(device), win)
        except (ApiError, HostRefused) as e:
            r = _state.host_of(e)
            if r is not None:
                raise failed(PEER, host=host_part(r)) from None
            assert isinstance(e, ApiError)
            raise failed(PEER, refused=_state.refused(e)) from None

    def _restart_pending(self) -> bool:
        return bool(self._c.store.restart())

    def _protocol_id(self, iface: IfName) -> str | None:
        """Пиры интерфейса окна — на идентификаторе протокола поставки (старые ссылки остаются со старым: он
        вморожен в каждую выданную); интерфейс, ставший основным, до перезапуска — тоже. Основной после
        перезапуска, пока запись поколения не доведена, — идентификатор из её отметки: настройка установки ещё
        прежняя; доведена — `None` (настройка уже записана и действует)."""
        c = self._c
        # имена — одним чтением (основной первым, за ним окно): порт зовут на каждую сборку конфига
        names = [str(n) for n in c.peers.iface_names()]
        promoted = c.store.restart()
        if (len(names) > 1 and str(iface) == names[1]) or (promoted and str(iface) == promoted):
            return _state.supply(c).protocol_id or None
        # отметка недописанного поколения — только пока процесс помнит, что она может стоять (`Tail.gen`, взводят
        # повышение, старт и доводка): без переезда порт базу ради неё не читает
        if c.tail.gen and names and str(iface) == names[0]:
            due = c.store.gen_due()
            if due is not None and due[1]:
                return due[1]
        return None

    # ── тактам и шагам старта этой сборки ────────────────────────────────────
    def _watch_tick(self) -> None:
        # хвост завершения — только пока процесс помнит, что он есть: в покое такт базу ради него не читает. Шаги
        # независимы: отказ доводки поколения не держит гашение прежнего основного, а оба — наблюдение переезда
        c = self._c
        if c.tail.decide:
            _promote.alone("исход завершения не разобран", lambda: _promote.decide(c))
        if c.tail.tell is not None:
            _promote.alone("слово о повышении", lambda: _promote.tell(c))
        if c.tail.gen:
            _promote.alone("запись поколения", lambda: _gen.tail(c))
        if c.tail.old:
            _promote.alone("гашение прежнего основного", lambda: _promote.retire_old(c))
        _watch.tick(c)

    def _restart_tick(self) -> None:
        _promote.restart_tick(self._c)

    def _prepare_tick(self) -> Moment | None:
        return _auto.tick(self._c)

    def _after_restart(self) -> None:
        _promote.after_restart(self._c)

    def _needed(self) -> None:
        _promote.needed(self._c)


__all__ = ["Migration"]
