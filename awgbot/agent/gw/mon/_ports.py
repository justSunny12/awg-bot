"""_ports.py — что монитору шлюза нужно от соседей, которые ещё в прежнем слое.

Общие порты хоста — в `agent/gw/host/_ports.py`; здесь — свои: тревоги с
гистерезисом, улики выхода наружу, сборка снимка для канала, месячный
накопитель трафика, имя бота шлюза, сторона резерва и шаги, которые тело зовёт
через объект сервисов (их подменяют тесты и соседи).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Protocol

from awgbot.agent.gw.host._ports import (Check, Conf, Facts, Guard, Kinds, Memory, Rec, Settings, StateDb, Status,
                                         Times)
from awgbot.agent.kernel.transit import Notification

__all__ = ["Adapter", "Alerts", "Channel", "Check", "Conf", "Evidence", "Facts", "Guard", "Hooks", "Kinds", "Memory",
           "Month", "Ports", "Rec", "Reserve", "Settings", "Snapshot", "StateDb", "Status", "Times"]


class Alerts(Protocol):
    def streak(self, keys: tuple[str, str, str], bad: bool | None, streak: int, on_text: str, off_text: str, *,
               loud: bool, critical: bool, kind_on: str, kind_off: str, variant: str) -> list[Notification]:
        """Гистерезис по стрикам — общий с сервером: тревога после N плохих
        замеров подряд, отбой после N хороших, «взведён» — по факту доставки.
        Прежним уведомлением — только серия линка (см. `_alerts.tick_alerts`)."""

    def advance(self, hi: int, lo: int, bad: bool, armed: bool, streak: int) -> tuple[int, int, str | None]:
        """Правило серий, общее с сервером: следующие счётчики плохих и хороших замеров и слово,
        которое пора сказать, — `high`, `recovered` или `None`. Ключей состояния не трогает."""


class Probe(Protocol):
    def verdict(self, rx: int, tx: int, *, minus: Callable[[int, int], tuple[int, int]],
                probe: Callable[[], Any], every: float, on_traffic: Callable[[Any], Any],
                back_is_rx: bool) -> tuple[Any, str]: ...


class Evidence(Protocol):
    def probe(self, threshold: int) -> Probe:
        """Состояние улик одного линка (общая механика с сервером)."""


class Snapshot(Protocol):
    def collect(self, *, mark_status: str, egress_ok: bool | None, peer_nets: tuple[bool, list[str]] | None,
                cfg: Rec, agent_bot: dict[str, str] | None = None, adapters: list[Rec] | None = None) -> Rec:
        """Снимок шлюза для канала — только из локального (юнит, конфиг линка, замок установки).
        `adapters` — новая форма канала: перечень адаптеров вместо имени одного бота."""


class Month(Protocol):
    def account(self, acc: Rec, rx: int, tx: int, month: str) -> Rec:
        """Месячный итог трафика линка: накопитель дельт."""


class Adapter(Protocol):
    """Что сказал о себе бот шлюза (ставит вход процесса) — читается при каждом обращении."""

    def bot_username(self) -> str: ...
    def bot_name(self) -> str: ...


class Reserve(Protocol):
    """Сторона резерва на шлюзе. Её нет у объекта сервисов — пусто: `{}` для панели, `None` для канала."""

    def panel_view(self) -> Rec: ...
    def quorum_panel_view(self) -> Rec: ...
    def snapshot(self) -> Rec | None: ...
    def quorum_snapshot(self) -> Rec | None: ...

    def srv_ep(self) -> str:
        """Адрес, на котором ядро держит линк с сервером AWG по свежему рукопожатию; пусто —
        линк не свежий или не узнать."""


class Channel(Protocol):
    online: bool

    def minus(self, slot_id: int, link_rx: int, link_tx: int) -> tuple[int, int]: ...


class Hooks(Protocol):
    """Шаги и соседи, которые прежний слой даёт подменить на своём экземпляре:
    тело зовёт их здесь, прежний метод с тем же именем — тело модуля напрямую."""

    @property
    def channel(self) -> Channel: ...

    def status(self) -> Status: ...
    def snapshot(self) -> Status: ...
    def cached_status(self, max_age_seconds: float) -> Status | None: ...
    def invalidate_static(self) -> None: ...
    def link_ok(self, st: Status) -> bool: ...
    def server_name(self) -> str: ...
    def module_label(self, modinfo_version: str) -> str: ...
    def egress_probe(self) -> float | None: ...
    def _streak_alert(self, key: str, bad: bool | None, streak: int, on_text: str, off_text: str,
                      loud: bool = True, critical: bool = True) -> list[Notification]: ...
    def _rf_note(self, text: str) -> str: ...
    # хост
    def link_status(self) -> tuple[bool, float | None, int, int]: ...
    def plumbing_checks(self) -> list[Check]: ...
    def tg_mark_missing(self, info: Rec | None = None) -> list[str]: ...
    def tg_mark_ensure(self, missing: list[str] | None = None) -> int: ...
    def gh_route_check(self, info: Rec | None) -> Check: ...
    def peer_nets_check(self, info: Rec | None) -> Check | None: ...
    def peer_nets_missing(self, info: Rec | None) -> list[str] | None: ...
    def uplink_policy_heal(self) -> list[str]: ...
    def _reassert_throttled(self, why: str) -> bool: ...
    def _reassert_due(self) -> bool: ...
    def _router_masq_stale_now(self) -> bool: ...
    def versions(self) -> tuple[str, str]: ...
    def kernel_coverage(self) -> tuple[list[str], int]: ...
    def gateway_mark_status(self) -> str: ...
    # локальная сеть, сервисы соседей, свои списки
    def lan_status(self) -> tuple[Rec, list[Check]]: ...
    def services_status(self) -> tuple[Rec, list[Check]]: ...
    def own_status(self) -> tuple[Rec, list[Check]]: ...
    # SSH-доступ, документ конфигурации, копия настроек — соседи прежнего слоя
    def invalidate_ssh_static(self) -> None: ...
    def ssh_reconcile(self, info: Rec | None = None) -> list[Notification]: ...
    def ssh_port_fact(self) -> Any: ...
    def ssh_checks(self, info: Rec | None, fact: Any = None) -> list[Check]: ...
    def ssh_screen(self, info: Rec | None = None, fact: Any = None, conf: bool = True) -> Rec: ...
    def cfg_fingerprints(self) -> Rec: ...
    def keep_fw_finish(self) -> bool: ...


@dataclass(frozen=True)
class Ports:
    hooks: Hooks
    db: StateDb
    mem: Memory
    guard: Guard
    facts: Facts
    kinds: Kinds
    settings: Settings
    times: Times
    alerts: Alerts
    evidence: Evidence
    snap: Snapshot
    month: Month
    adapter: Adapter
    reserve: Reserve
    conf: Callable[[], Conf]
