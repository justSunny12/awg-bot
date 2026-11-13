"""ops.py — монитор шлюза: тревоги с гистерезисом, тик, сводка, снимок для панели и канала, выход наружу.

Тела — функциями по частям (`_alerts`, `_status`, `_snapshot`, `_egress`);
здесь — исполнитель с прежними именами для прежнего слоя (ответы — прежние;
тревоги серий и разовые слова тика — событиями очереди `events`, серия линка и
порт sshd — `Notification` прежними словами) и операция договора `health` в его
типах.

Агент на шлюзе — наблюдаемость линка, обвязки и железа, тревоги с
гистерезисом. Каждая проба возвращает данные, а не бросает: отказ службы
хоста на тике — значение по умолчанию; панель обязана рисоваться и на
полумёртвом шлюзе — именно тогда она нужнее всего.
"""
from __future__ import annotations

from typing import Callable, Final

from awgbot.agent.gw.mon import _alerts, _egress, _snapshot, _status
from awgbot.agent.gw.mon._ports import Ports, Rec, Status
from awgbot.agent.gw.model import Check, Health
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.events import Emitter, LogEmitter
from awgbot.agent.kernel.transit import Notification
from awgbot.proto.types import Moment

__all__ = ["Mon", "Ports"]


class Mon:
    def __init__(self, *, clock: Clock, ports: Ports, events: Emitter | None = None,
                 attn: Callable[[], int | None] | None = None) -> None:
        """`events` — очередь событий сборки; у объекта прежнего слоя без агента её нет —
        выпуск строкой журнала. `attn` — число ждущих администратора событий у шлюза без своего
        канала (`None` — канал свой, поля в снимке нет); не назван — поля нет."""
        self.clock: Final = clock
        self.p: Final = ports
        self.events: Final[Emitter] = events if events is not None else LogEmitter()
        self.attn: Final = attn

    # ── тревоги и тик ───────────────────────────────────────────────────────
    def streak_alert(self, key: str, bad: bool | None, streak: int, on_text: str, off_text: str,
                     loud: bool = True, critical: bool = True) -> list[Notification]:
        return _alerts.streak_alert(self, key, bad, streak, on_text, off_text, loud, critical)

    def streak_told(self, kind: str, variant: str, armed: bool) -> None:
        """Действие после доставки тревоги или отбоя серии: «взведено» / «снято»."""
        _alerts.streak_told(self, kind, variant, armed)

    def monitor_tick(self) -> list[Notification]:
        return _alerts.monitor_tick(self)

    def tick_alerts(self, st: Status, streak: int) -> list[Notification]:
        return _alerts.tick_alerts(self, st, streak)

    # ── сводка ──────────────────────────────────────────────────────────────
    def server_name(self) -> str:
        return _status.server_name(self)

    def account_traffic(self, rx: int, tx: int) -> tuple[int, int]:
        return _status.account_traffic(self, rx, tx)

    def invalidate_static(self) -> None:
        _status.invalidate_static(self)

    def static(self) -> tuple[tuple[str, str], tuple[list[str], int], str | None]:
        return _status.static(self)

    def module_label(self, modinfo_version: str) -> str:
        return _status.module_label(self, modinfo_version)

    def status(self) -> Status:
        return _status.status(self)

    def link_ok(self, st: Status) -> bool:
        return _status.link_ok(self, st)

    def snapshot(self) -> Status:
        return _status.snapshot(self)

    def gw_snapshot(self) -> Rec:
        return _snapshot.gw_snapshot(self)

    def cached_status(self, max_age_seconds: float) -> Status | None:
        return _status.cached_status(self, max_age_seconds)

    def panel_status(self, fresh: bool) -> Status:
        return _status.panel_status(self, fresh)

    # ── выход наружу ────────────────────────────────────────────────────────
    def egress_probe(self) -> float | None:
        return _egress.egress_probe(self)

    def egress_idle_seconds(self) -> float:
        return _egress.egress_idle_seconds(self)

    # ── договор ─────────────────────────────────────────────────────────────
    def health(self) -> Health:
        """Здоровье шлюза живым снимком: снимок для панели при этом не пишется."""
        st = self.status()
        age = st.handshake_age
        checks = [Check(name=str(c.name)[:64], ok=c.ok, detail=str(c.detail)[:500], group=str(c.group)[:16])
                  for c in st.checks if not getattr(c, "off", False)]
        return Health(link_up=bool(st.link_up), handshake_age_s=None if age is None else max(0, int(age)),
                      egress_ok=st.egress_ok, checks=checks, at=Moment(self.clock.moment()))
