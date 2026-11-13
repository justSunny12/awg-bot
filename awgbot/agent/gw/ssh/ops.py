"""ops.py — SSH-доступ шлюза (раздел «🛡 SSH-доступ» бота шлюза, `awg-bot ssh …`).

Три вещи, которых нет у сервера AWG:
  • порт — ФАКТ, а не настройка: sshd_config на шлюзе может принадлежать
    OMV, и порт задаёт он. Модуль читает слушающие сокеты sshd каждый такт и
    держит таблицу awg_gw_guard на этом порту (SSH_PORT в firewall.env →
    перевыставление), говоря один раз на значение;
  • чужой владелец sshd_config (OMV, иной генератор) — смена порта отказана
    с указанием, где менять: иначе настройка проживёт до первого «Применить»
    в OMV, а проброс на роутере человек уже перевёл;
  • фильтр снаружи (цепочка ssh_in) — только для порта SSH и только для
    не-туннельных источников: локальная сеть, сервер и подсети других шлюзов
    открыты всегда, поэтому запереться нельзя и таймер отката не нужен. Имена
    DynDNS резолвит модуль и правит наборы ssh_allow4 / server4 / lan4 напрямую.

Тела — функциями по частям (`_read`, `_act`, `_tick`); здесь — исполнитель с
прежними именами для прежнего слоя и договора шлюза. Отказы действий —
`failed{why}` (коды — `agent/gw/model.py`); слова к ним — у прежней обёртки и
у бота. Память процесса (кэш владельца, факт порта такта, отметка последнего
перевыставления) живёт на объекте сервисов, как жила: её читает монитор.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.gw.ssh import _act, _read, _tick
from awgbot.agent.gw.ssh._ports import Check, Fact, Owner, Ports, Rec
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.events import Emitter, LogEmitter

__all__ = ["Ports", "Ssh"]


class Ssh:
    def __init__(self, *, clock: Clock, ports: Ports, events: Emitter | None = None) -> None:
        """`events` — очередь событий сборки; у объекта прежнего слоя без агента её нет —
        выпуск строкой журнала."""
        self.clock: Final = clock
        self.p: Final = ports
        self.events: Final[Emitter] = events if events is not None else LogEmitter()

    # ── чтения ──────────────────────────────────────────────────────────────
    def static(self) -> tuple[Owner, int, bool]:
        return _read.static(self)

    def invalidate_static(self) -> None:
        _read.invalidate_static(self)

    def allow_current(self) -> list[str]:
        return _read.allow_current(self)

    def port_fact(self, env: dict[str, str] | None = None) -> Fact:
        return _read.port_fact(self, env)

    def resolve(self, allow: list[str], env: dict[str, str]) -> tuple[list[str], list[str], list[str]]:
        return _read.resolve(self, allow, env)

    def screen(self, info: Rec | None = None, fact: Fact | None = None, conf: bool = True) -> Rec:
        return _read.screen(self, info, fact, conf)

    def port_busy(self, port: int) -> str:
        return _read.port_busy(self, port)

    def merge_nets(self, entries: list[str]) -> list[str]:
        return _read.merge_nets(self, entries)

    # ── действия ────────────────────────────────────────────────────────────
    def port_change(self, port: int) -> int:
        return _act.port_change(self, port)

    def allow_add(self, raw: str) -> list[str]:
        return _act.allow_add(self, raw)

    def allow_remove(self, entry: str) -> list[str]:
        return _act.allow_remove(self, entry)

    def filter_on(self) -> None:
        _act.filter_on(self)

    def filter_off(self) -> None:
        _act.filter_off(self)

    def sync_sets(self, info: Rec | None = None) -> Rec:
        return _act.sync_sets(self, info)

    # ── такт монитора ───────────────────────────────────────────────────────
    def reconcile(self, info: Rec | None = None, fact: Fact | None = None) -> None:
        _tick.reconcile(self, info, fact)

    def port_followed(self, cur: str, port: int, ok: bool) -> None:
        _tick.port_followed(self, cur, port, ok)

    def checks(self, info: Rec | None, fact: Fact | None = None) -> list[Check]:
        return _tick.checks(self, info, fact)
