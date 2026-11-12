"""
agentports_updates_fleet.py — порты части набора модуля обновлений агента над прежним слоем.

Каждая операция зовёт прежний метод `services` по имени в момент вызова: тесты
подменяют методы на экземпляре (`fleet_releases`, `_generation_ceiling`,
`apply_update`…), гостевой экземпляр заменяет отказом `fleet_run` и `fleet_start`,
и подмена доходит до модуля. Форма вызова прежнего метода — та же, что была в
прежнем теле; где прежний код спрашивал `hasattr(self, …)` или `getattr(self, …)`
о соседе, порт молчит, если соседа нет. Метка отката сервера сторожем — функциями
меток прежнего пути в момент вызова (тот же модуль, что у своей установки агента).
Отказ резерва переводится в код здесь же, в точке отказа: какой отказчик сработал —
тот код, исключение несёт его и прежний отказ словами.

Память процесса набора (замок такта, момент запуска, записанные причины ожидания)
живёт модулем прежнего пути `domain/fleet/order.py` и читается при каждом
обращении: она одна на процесс, а не на сборку агента, и подмена атрибута модуля в
тестах доходит до тела.
"""
from __future__ import annotations

from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.updates.fleet.ops import Ports, ReserveRefused
from awgbot.agent.updates.model import AWAY, HOSTING, WAITING
from awgbot.common import config
from awgbot.domain.services import agentports_reserve


class _Slots:
    def __init__(self, services) -> None:
        self._s = services

    def rows(self):
        return self._s.db.gateways()

    def row(self, slot):
        return self._s.db.gateway(slot)

    def device(self, device):
        return self._s.db.get_device(device)

    def session(self, slot):
        return self._s.gwlink_session(slot)

    def snapshot(self, slot):
        return self._s.gwlink_snapshot(slot)

    def caps(self, slot):
        return self._s.gwlink_agent_caps(slot)

    def name(self, row):
        return self._s._gw_name(row)

    def seen(self, slot):
        s = self._s
        return s.db.get_state(s._gwlink_key(s._GWLINK_SEEN_KEY, slot)) or ""

    def active(self):
        return self._s.active_gateway()

    def bot(self, slot):
        return self._s.gw_bot_identity(slot)

    def rekey_active(self, slot):
        return self._s.gateway_rekey_active(slot)

    def join_active(self):
        return self._s.gwjoin_active()

    def state_key(self, slot):
        from awgbot.domain.fleet.state import slot_key
        return slot_key(slot)


class _Setup:
    def installed(self):
        return str(config.INSTALLED_VERSION)

    def guest(self):
        return bool(config.GUEST)


class _SelfUpdate:
    def __init__(self, services) -> None:
        self._s = services

    def cached(self):
        return self._s._update_cached_releases(strict=False)

    def ceiling(self):
        return self._s._generation_ceiling()

    def gate(self, peers):
        from awgbot.domain.selfupdate import UpdatePeer
        return self._s._update_gate([UpdatePeer(slot=slot, name=name, version=version, fresh=True)
                                     for slot, name, version in peers])


class _Reserve:
    def __init__(self, services) -> None:
        self._s = services
        self._r = agentports_reserve.of(services)

    def refuse_if_away(self) -> None:
        """Отказчик «пользователи не дома»: мои у второго сервера — `reserve_away`,
        его у меня — `reserve_hosting` (тем же признаком, что у отказчика)."""
        verdict, e = self._r.away_refused()
        if e is not None:
            raise ReserveRefused({"why": AWAY if verdict.why == "away" else HOSTING, "peer": verdict.peer}, e)

    def refuse_update_if_waiting(self) -> None:
        """Отказчик ожидания: мой хвост ещё переносится — `tail`, иначе жду журнал — `journal`."""
        s = self._s
        if not hasattr(s, "reserve_refuse_update_if_waiting"):
            return
        try:
            s.reserve_refuse_update_if_waiting()
        except ServiceError as e:
            wait = "tail" if s.reserve_tail_blocks() else "journal"
            raise ReserveRefused({"why": WAITING, "wait": wait, "peer": s.reserve_peer_name()}, e) from None

    def after(self, tag, floor):
        a = self._r.after_version(tag, floor)
        if a is None:
            return {}
        return {"out": a.out, "in": a.inn, "line": a.line, "name": a.peer, "version": a.version, "floor": a.floor,
                "peer_version": a.peer_version, "peer_floor": a.peer_floor, "back": a.back}

    def barred(self):
        barred = getattr(self._s, "reserve_quorum_barred", None)
        return barred is not None and bool(barred())


class _Memory:
    def lock(self):
        from awgbot.domain.fleet import order
        return order._LOCK

    def started(self):
        from awgbot.domain.fleet import order
        return order._STARTED

    def wait_noted(self):
        from awgbot.domain.fleet import order
        return order._WAIT_NOTED


class _Hooks:
    def __init__(self, services) -> None:
        self._s = services

    def run(self):
        return self._s.fleet_run()

    def releases(self):
        return self._s.fleet_releases()

    # шаг сервера сборка агента отдаёт набору собранным шагом (agent/updates/self/server.py,
    # fleet_ports) — эти три зовутся, только если набор собран без шага
    def server_wait(self, run, out):
        return self._s._fleet_server_wait(run, out)

    def server_mark(self, run, kind, want) -> None:
        self._s._fleet_server_mark(run, kind, want)

    def server_settled(self):
        return self._s.fleet_server_settled()

    def start(self, tag):
        return self._s.fleet_start(tag)


class _Marks:
    def rolled_mark(self):
        from awgbot.domain.selfupdate import marks
        return marks.rolled_mark()

    def rolled_minutes(self, mark):
        from awgbot.domain.selfupdate import marks
        return marks.rolled_minutes(mark)

    def rolled_mark_take(self, mark, tag):
        from awgbot.domain.selfupdate import marks
        return marks.rolled_mark_take(mark, tag)

    def drop_rolled_mark(self, at) -> None:
        from awgbot.domain.selfupdate import marks
        marks.drop_rolled_mark(at)

    def rolled_pending(self):
        from awgbot.domain.selfupdate import marks
        return marks.rolled_pending()


def ports(services) -> Ports:
    from awgbot.domain.fleet.words import Words
    return Ports(slots=_Slots(services), setup=_Setup(), selfupdate=_SelfUpdate(services),
                 reserve=_Reserve(services), words=Words(), memory=_Memory(), hooks=_Hooks(services),
                 marks=_Marks())
