"""tick.py — такт перехода: идёт раз в `TICK_S`, пока запись перехода есть; записи нет — только страховочный ход (два чтения
записи) раз в `GUARD_S`.

Кто ставит следующий ход: сам ход, пока запись не пуста, и слово сервера или шаг старта, после которых она не пуста.
На этом такте держится возврат на прежние ключи: потерянный ход — потерянный шлюз. Поэтому:

- следующий ход ставится и после сбоя (`finally`), в тот же срок: правило повтора планировщика (минута и дальше
  вдвое) для срока переключения велико. Его повтор остаётся лишним ходом, шаг от него ничего не меняет;
- запись не прочитана — это «не узнать», а не «перехода нет»: ход ставится;
- слово, пришедшее, пока ход уже ждёт, его не отодвигает (`Timer.after` заменил бы срок): сервер, повторяющий слова
  чаще такта, иначе держал бы шлюз на неработающих ключах. Ждущий ход, просроченный дольше такта, считается
  потерянным и ставится заново;
- ход не исполнился вовсе (планировщику не дали: `Writes` не ответил) — цепочку продолжит страховочный.

Порядок без замка: слово сперва пишет запись, потом смотрит, ждёт ли ход; ход сперва забывает свой срок, потом читает
запись. Поэтому либо ход увидит новую запись, либо слово увидит, что хода нет, и поставит его.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.gw.rekey import search
from awgbot.agent.gw.rekey.ctx import Ctx
from awgbot.agent.gw.rekey.model import TICK_S
from awgbot.agent.kernel.sched import Timer

STEP_JOB: Final = "gw.rekey.step"


class Tick:
    def __init__(self, ctx: Ctx, timer: Timer) -> None:
        self._ctx: Final = ctx
        self._timer: Final = timer
        self._due: float | None = None                 # срок ждущего хода (монотонный); хода нет или он идёт — `None`

    def run(self) -> None:
        """Ход такта; он же — шаг старта: перезапуск посреди перехода продолжает его сразу."""
        began = self._ctx.monotonic()
        self._due = None
        try:
            search.step(self._ctx)
        finally:
            if self._going():
                # долгий ход (постановка конфига) не сдвигает следующий: срок — от начала хода, по сетке такта
                self._arm(TICK_S - int(self._ctx.monotonic() - began) % TICK_S)

    def follow(self) -> None:
        """После слова сервера: запись есть, а хода никто не ждёт — поставить."""
        if not self._going():
            return
        due = self._due
        if due is None or self._ctx.monotonic() > due + TICK_S:
            self._arm(TICK_S)

    def _arm(self, seconds: int) -> None:
        self._timer.after(STEP_JOB, seconds)
        self._due = self._ctx.monotonic() + seconds

    def _going(self) -> bool:
        try:
            return bool(self._ctx.store.rec())
        except Exception:                              # noqa: BLE001 — не узнать: ход прочтёт запись ещё раз
            return True


__all__ = ["STEP_JOB", "Tick"]
