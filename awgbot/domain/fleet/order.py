"""order.py — часть пакета fleet (см. __init__): ход набора вперёд — старт,
шаг сервера, очередь шлюзов, ответы шлюзов, фиксация — переходник над модулем
набора агента (`awgbot/agent/updates/fleet/_order.py`, там же правила хода).

Итог такта `FleetOut` — тот же класс, что у модуля: модуль кладёт в него факты,
переходник строит из них прежние уведомления прежними текстами (notes.py), и
слушатель канала, живое сообщение и шаги прежнего слоя (откат, шаг сервера)
работают с ним как прежде.

Память процесса набора — здесь, одна на процесс, а не на сборку агента: замок
такта (`_LOCK`: слушатель, кнопка и старт решают в разных потоках, откат и шаг
сервера берут тот же), момент запуска процесса (`_STARTED`: от него окно
ожидания переподключения шлюзов) и записанные в журнал причины ожидания хода
(`_WAIT_NOTED`, кодом с данными). Модуль читает их портом в момент вызова.
"""
from __future__ import annotations

import threading

from awgbot.agent.updates.fleet._common import GW_STEP_MAX_S, LOST_AFTER_S, Out as FleetOut  # noqa: F401
from awgbot.agent.updates.fleet._common import upd_body as _upd_body  # noqa: F401
from awgbot.util import timeutil

from .notes import told

_STARTED = timeutil.now()       # запуск этого процесса: от него окно ожидания переподключения шлюзов
_WAIT_NOTED: dict = {}          # id хода → последняя записанная в журнал причина ожидания (кодом)

_LOCK = threading.RLock()       # один такт за раз: слушатель, кнопка и старт решают в разных потоках


def _now_iso() -> str:
    return timeutil.to_iso(timeutil.now())


def _since(iso: str) -> float:
    try:
        return timeutil.elapsed(timeutil.parse_iso(iso))
    except ValueError:
        return 0.0


class FleetOrderMixin:
    """Ход набора вперёд."""

    # ── старт ────────────────────────────────────────────────────────────────

    def fleet_start(self, tag: str) -> str:
        """«⬆️ Обновить»: начать ход к tag. Пусто — начат; иначе причина
        (всплывашкой): идёт ход, цель сменилась, сервер не на сборке из выпуска."""
        return self.agent.fleet.start(tag)

    def _fleet_links_busy(self) -> bool:
        """Идёт смена ключей линка или сопряжение: ход набора их ждёт."""
        return self.agent.fleet.links_busy()

    def update_applied_note(self, pending: str, ok: bool):
        """Итог своего обновления после перезапуска (selfupdate/core): в ходе
        набора — без отдельного сообщения, о нём говорит живое сообщение
        набора; вне хода — обычный итог роли (DEFAULT_NOTE)."""
        from awgbot.domain.selfupdate.core import DEFAULT_NOTE
        return None if self.agent.fleet.running() else DEFAULT_NOTE

    def fleet_set_message(self, chat_id: int, message_id: int) -> None:
        self.agent.fleet.set_message(chat_id, message_id)

    # ── такт ─────────────────────────────────────────────────────────────────

    def fleet_tick(self) -> FleetOut:
        """Следующий шаг набора по фактам. Вне хода — догон и следование
        шлюзов за выпуском набора."""
        return told(self, self.agent.fleet.tick())

    def _fleet_expect(self, run: dict, gws: list) -> None:
        self.agent.fleet.expect(run, gws)

    def fleet_expect_view(self, run: dict, gws: list) -> dict:
        """Кого ход ждёт после перезапуска сервера и до какого момента (ISO): {slots, until}."""
        return self.agent.fleet.expect_view(run, gws)

    def _fleet_expecting(self, run: dict, gws: list) -> bool:
        return self.agent.fleet.expecting(run, gws)

    def _fleet_commit(self, run: dict, out: FleetOut) -> FleetOut:
        return told(self, self.agent.fleet.commit(run, out))

    # ── ответы шлюзов ────────────────────────────────────────────────────────

    def fleet_ack(self, slot_id: int, msg: dict) -> FleetOut:
        """`upd_ack` шлюза: записать итог; неудача доступного шлюза в ходе —
        откат набора; вне хода — повторы."""
        return told(self, self.agent.fleet.ack(slot_id, msg))
