"""
agentports_updates_fleet.py — порты части набора модуля обновлений агента над прежним слоем.

Каждая операция зовёт прежний метод `services` по имени в момент вызова: тесты
подменяют методы на экземпляре (`fleet_releases`, `_generation_ceiling`,
`apply_update`…), гостевой экземпляр заменяет отказом `fleet_run` и `fleet_start`,
и подмена доходит до модуля. Форма вызова прежнего метода — та же, что была в
прежнем теле; где прежний код спрашивал `hasattr(self, …)` или `getattr(self, …)`
о соседе, порт молчит, если соседа нет. Метка отката сервера сторожем — функциями
меток прежнего пути в момент вызова (тот же модуль, что у своей установки агента).

Память процесса набора (замок такта, момент запуска, записанные причины ожидания)
живёт модулем прежнего пути `domain/fleet/order.py` и читается при каждом
обращении: она одна на процесс, а не на сборку агента, и подмена атрибута модуля в
тестах доходит до тела.
"""
from __future__ import annotations

from awgbot.agent.updates.fleet.ops import Ports
from awgbot.agent.updates.model import AWAY, HOSTING, WAITING
from awgbot.common import config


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

    def refuse_if_away(self) -> None:
        if hasattr(self._s, "reserve_refuse_if_away"):
            self._s.reserve_refuse_if_away()

    def refuse_update_if_waiting(self) -> None:
        if hasattr(self._s, "reserve_refuse_update_if_waiting"):
            self._s.reserve_refuse_update_if_waiting()

    def refusal(self):
        """Те же условия и тот же порядок, что у отказов резерва прежними словами."""
        s = self._s
        if not hasattr(s, "reserve_paired") or not s.reserve_paired():
            return None
        peer = s.reserve_peer_name()
        if s.reserve_away():
            return {"why": AWAY, "peer": peer}
        if s.reserve_in() in ("taking", "serving", "releasing"):
            return {"why": HOSTING, "peer": peer}
        if s.reserve_tail_blocks():
            return {"why": WAITING, "wait": "tail", "peer": peer}
        from awgbot.agent.reserve.journal.tail import c9_wait_raw
        if c9_wait_raw(s.db):
            return {"why": WAITING, "wait": "journal", "peer": peer}
        return None

    def after(self, tag, floor):
        if not hasattr(self._s, "reserve_after_version"):
            return {}
        return self._s.reserve_after_version(tag, floor) or {}

    def barred(self):
        barred = getattr(self._s, "reserve_quorum_barred", None)
        return barred is not None and bool(barred())

    def pair_after(self, tag, floor):
        shift = self.after(tag, floor)
        if not shift:
            return ""
        from awgbot.domain.services.reserve import compat_after
        return compat_after.text(shift)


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
