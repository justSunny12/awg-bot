"""upd.py — команда набора обновлений на стороне шлюза: `upd`, `upd_commit`,
`upd_revert` с сервера и ответ `upd_ack`.

Проверки, ступень и ход — в домене (domain/gateway/upd.py); здесь — когда:
занят — ждём факта не дольше 10 минут; принято — случайная пауза 20–120 с
(шлюзы одного сервера не стартуют синхронно), затем апдейтер. Новый процесс
доводит команду по первому слову сервера (`_upd_resume`): ответ «done» —
только после того, как сторож обновления снят (удержание прежнего на месте);
ждём этого не дольше окна сторожа шлюза и минуты сверху (settle_max_s).
Ответ, не ушедший по каналу, ждёт следующей сессии.
"""
from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from awgbot.agent.gw.channel._ports import events_of, host
from awgbot.agent.gw.channel._services import Rec
from awgbot.agent.gw.channel.common import log
from awgbot.agent.kernel.events import Emitter
from awgbot.proto import events as ev
from awgbot.proto.events_types import fits
from awgbot.render.gateway.server import RETRY_WORDS

if TYPE_CHECKING:
    from awgbot.agent.gw.channel._client import Client

BUSY_POLL_S = 15
PAUSE_S = (20, 120)
SETTLE_POLL_S = 5


def settle_max_s() -> int:
    """Сколько ждать снятия сторожа: его окно (updates.guard_minutes шлюза) и
    минута сверху — дольше ждать нечего, сторож уже решил."""
    return host().marks.guard_minutes() * 60 + 60


def _bare(tag: object) -> str:
    """Версия команды полем события — без буквы «v»: её ставят слова."""
    return str(tag or "").removeprefix("v")


def say_failed(events: Emitter, cmd: Rec) -> None:
    """Обновление по команде сервера не удалось — событием. Вариант — почему пришла
    команда: ход набора (подробности — в чате бота сервера) или догон и следование
    (сервер повторит сам — через сколько, по прошлым неудачам, или уже не будет)."""
    tries = int(cmd.get("tries") or 0)
    # слова различают только «вернулся» (rolled_back) и «не выполнено» — пустое состояние читалось вторым
    fields: Rec = {"version": _bare(cmd.get("target")), "reason": str(cmd.get("error") or ""),
                   "state": str(cmd.get("state") or "failed"), "tries": tries}
    prev = _bare(cmd.get("prev"))
    if fits("version", prev):
        fields["prev"] = prev
    if str(cmd.get("why") or "") not in ("catchup", "follow"):
        events.emit(ev.evt_gateway_update_failed, "fleet", fields)
    elif tries < len(RETRY_WORDS):
        events.emit(ev.evt_gateway_update_failed, "retry", fields)
    else:
        events.emit(ev.evt_gateway_update_failed, "final", fields)


def say_reverted(events: Emitter, cmd: Rec) -> None:
    """Откат набора по команде сервера — событием."""
    events.emit(ev.evt_gateway_reverted, "", {"version": _bare(cmd.get("target")),
                                              "prev": _bare(cmd.get("revert_to") or cmd.get("prev"))})


class UpdMixin:
    async def flush_upd_ack(self: Client) -> bool:
        pending = await asyncio.to_thread(self.services.upd_ack_pending)
        if not pending or self._writer is None:
            return False
        if not await self._send("upd_ack", pending, pad=host().gwlink.PAD_DELTA):
            return False
        await asyncio.to_thread(self.services.upd_ack_clear)
        return True

    async def _upd_notify(self: Client, what: str) -> None:
        """Человеку — событием: неудача обновления, откат набора."""
        cmd = await asyncio.to_thread(self.services.upd_cmd)
        say = say_failed if what == "failed" else say_reverted
        try:
            await asyncio.to_thread(say, events_of(self.services), cmd)
        except Exception as e:                            # noqa: BLE001
            log.warning("набор: строка в чат бота шлюза не ушла: %s", e)

    def _upd_start(self: Client, *, revert: bool = False) -> None:
        task = self.__dict__.get("_upd_task")
        if task is not None and not task.done():
            return
        self.__dict__["_upd_task"] = asyncio.get_running_loop().create_task(self._upd_run(revert=revert))

    async def _upd_in(self: Client, msg: Rec) -> None:
        res = await asyncio.to_thread(self.services.upd_in, msg)
        if res == "bad":
            log.info("канал линка: команда обновления не разобрана — игнорирую")
            return
        if res == "same":
            ack = await asyncio.to_thread(self.services.upd_current_ack)
            await self._send("upd_ack", ack, pad=host().gwlink.PAD_DELTA)
            return
        if res == "busy":
            await self.flush_upd_ack()
            return
        log.info("набор: команда сервера — обновиться до %s", msg.get("target"))
        self._upd_start()

    async def _upd_run(self: Client, *, revert: bool = False) -> None:
        svc = self.services
        try:
            waited = 0
            while True:
                busy = await asyncio.to_thread(svc.upd_busy)
                if not busy:
                    break
                if waited >= svc_busy_wait():
                    log.warning("набор: команда %s не принята — занят: %s", "отката" if revert else "обновления", busy)
                    await asyncio.to_thread(svc._upd_state, "revert_failed" if revert else "refused",
                                            error=f"занят: {busy}")
                    await self.flush_upd_ack()
                    return
                await asyncio.sleep(BUSY_POLL_S)
                waited += BUSY_POLL_S
            plan = svc.upd_revert_plan if revert else svc.upd_plan
            step, outcome, reason = await asyncio.to_thread(plan)
            if outcome == "done":
                log.info("набор: %s — уже на цели, делать нечего", "откат" if revert else "обновление")
                await asyncio.to_thread(svc._upd_state, "reverted" if revert else "done")
                await self.flush_upd_ack()
                return
            if outcome != "step":
                log.warning("набор: %s не выполнено (%s): %s", "откат" if revert else "обновление", outcome, reason)
                await asyncio.to_thread(svc._upd_state, "revert_failed" if revert else outcome, error=reason)
                await self.flush_upd_ack()
                if not revert:
                    await self._upd_notify("failed")
                return
            if not revert:
                await asyncio.to_thread(svc.upd_accept, step)
                await self.flush_upd_ack()
            await asyncio.sleep(host().package.random.uniform(*PAUSE_S))
            log.info("набор: ступень %s — скачиваю и ставлю", getattr(step, "tag", step))
            try:
                await asyncio.to_thread(svc.upd_apply, step)
                log.info("набор: ступень %s запущена — апдейтер перезапустит агент", getattr(step, "tag", step))
            except Exception as e:                        # noqa: BLE001 — сеть, sha256, место
                log.warning("набор: ступень %s не запустилась: %s", getattr(step, "tag", step), e)
                await asyncio.to_thread(svc._upd_state, "revert_failed" if revert else "failed", error=str(e))
                await self.flush_upd_ack()
                if not revert:
                    await self._upd_notify("failed")
        except asyncio.CancelledError:
            raise
        except Exception as e:                            # noqa: BLE001
            log.warning("набор: команда обновления не доведена: %s", e)

    async def _upd_resume(self: Client) -> None:
        """Новый процесс, первое слово сервера: довести команду."""
        svc = self.services
        cmd = await asyncio.to_thread(svc.upd_cmd)
        if cmd.get("state") == "applying":
            waited, limit = 0, settle_max_s()
            while not await asyncio.to_thread(svc.upd_settled) and waited < limit:
                await asyncio.sleep(SETTLE_POLL_S)        # ждём факта: сторож снят — удержание на месте
                waited += SETTLE_POLL_S
        res = await asyncio.to_thread(svc.upd_resume)
        if res in ("done", "rolled_back", "failed", "reverted", "revert_failed"):
            await self.flush_upd_ack()
            if res in ("rolled_back", "failed"):
                await self._upd_notify("failed")
            elif res == "reverted":
                await self._upd_notify("reverted")
        elif res == "next":
            self._upd_start()
        elif res == "check":
            self._upd_start(revert=cmd.get("state") == "reverting")

    async def _upd_commit(self: Client, msg: Rec) -> None:
        await asyncio.to_thread(self.services.upd_commit, msg)

    async def _upd_revert(self: Client, msg: Rec) -> None:
        res = await asyncio.to_thread(self.services.upd_revert, msg)
        if res == "same":
            ack = await asyncio.to_thread(self.services.upd_current_ack)
            await self._send("upd_ack", ack, pad=host().gwlink.PAD_DELTA)
        elif res == "done":
            await self.flush_upd_ack()
        elif res == "remote":
            self._upd_start(revert=True)


def svc_busy_wait() -> int:
    return host().fleet.busy_wait_s()
