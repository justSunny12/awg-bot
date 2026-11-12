"""
outbound_take.py — часть пакета reserve (см. __init__): «мои пользователи» — чем
забирать канал Telegram и когда сказать человеку, что забрать не выходит.

Забирает модуль канала (agent/channels/telegram, операция `take`) по действию
исполнителя: `take_tg` — шаг возврата, `take_home` — зависший вебхук резерва и рычаг
«вернуть без резерва», `pult_take` — пульт (и он же из терминала). Попытки он считает
сам, по ключу (эпоха, вид шага); здесь — эпоха попытки и номер попытки, на которой пора
сказать человеку, и само уведомление.

Шаг возврата повторяет попытку каждым тактом (3 с) и говорит один раз после сотой
попытки такта (~5 минут): вход в шаг, который выдаёт первую попытку сам (возврат без
реплики, журнал — отметка `take_tg_tries = 0`), её в счёт не берёт, вход после
перезапуска отметку снимает. Сказано — в `rsv_out` эпохой (`take_tg_told_e`): перезапуск
процесса посреди шага второго уведомления не даёт, следующий возврат (новая эпоха)
говорит снова. Рычаг «без резерва» говорит по сроку от своего начала — тактом
(outbound_return `_tick_force_take`); зависший вебхук и пульт — без уведомления.
"""
from __future__ import annotations

from awgbot.common import config

from awgbot.agent.kernel.transit import Notification
from awgbot.proto import events as ev
from typing import Any

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
rn: Any = None                                      # awgbot.domain.notices.reserve — в момент вызова
ReserveTakeMixin: Any = None                        # прежний класс-примесь: собирает прежний путь

TAKE_TG_TELL = 100        # шаг take_tg: столько попыток такта подряд (~5 минут отказов) — сказать человеку


def reserve_tg_epoch(self) -> int:
    """Эпоха решений пары сейчас — ключ счёта попыток модуля канала; не прочитана — 0."""
    try:
        return int(self.db.jrn_meta()["epoch"])
    except Exception:                                     # noqa: BLE001
        return 0

def reserve_tg_take_plan(self, kind: str) -> dict:
    """Попытка забрать канал по действию `kind`: `epoch`, `forced` (вторая сторона недоступна
    или её право вышло — всё, кроме шага возврата), `step` — вид шага счёта, `tell_at` — на
    какой попытке подряд сказать человеку (0 — не говорить)."""
    plan = {"epoch": self.reserve_tg_epoch(), "forced": kind != "take_tg", "step": kind, "tell_at": 0}
    if kind == "take_tg":
        out = self._out()
        plan["tell_at"] = TAKE_TG_TELL + (1 if out.get("take_tg_tries") == 0 else 0)
    return plan

def reserve_tg_take_stuck(self, kind: str, epoch: int) -> list[tuple]:
    """Модуль канала: на этой попытке пора сказать, что забрать не выходит. Шаг возврата —
    со звуком, один раз на эпоху; остальным видам уведомления нет."""
    if kind != "take_tg":
        return []
    out = self._out()
    if out.get("take_tg_told_e") == int(epoch):
        return []
    self.rsv_update("rsv_out", take_tg_told_e=int(epoch))
    text = rn.take_tg_stuck(self.reserve_peer_name())
    return [("notify", [Notification(tg_id=int(config.ADMIN_ID), force_sound=True, text=text,
                                     kind=ev.evt_channel_take_stuck)])]
