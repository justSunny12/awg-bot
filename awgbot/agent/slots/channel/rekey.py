"""rekey.py — смена ключей линка на стороне слушателя: link_next, link_ack, link_go, переключение ВПС, фиксация hello, link_done, сроки, возврат на старте."""
from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any, Iterable

from awgbot.agent.slots.channel._ports import host
from awgbot.agent.slots.channel.common import log

if TYPE_CHECKING:
    from awgbot.agent.slots.channel._server import Server

COMMIT_DELAY = 2.0      # с: link_go успевает уйти в сокет до переподъёма линка ВПС
REKEY_WAIT_EXTRA = 10.0  # с сверх срока отправки: link_next читает .next линка и отзыв в потоках цикла


class RekeyMixin:
    async def notes(self: Server, notes: Iterable[Any] | None) -> None:
        """Уведомления админу о событиях перехода — крючком, который ставит main."""
        pkg = host().package                              # крючки уведомлений — на пакете
        if notes and pkg._on_notes is not None:
            try:
                await pkg._on_notes(list(notes))
            except Exception as e:                        # noqa: BLE001
                log.warning("канал линка: уведомления о смене ключей не ушли: %s", e)

    async def rekey_boot(self: Server) -> None:
        """Возврат на старте — один раз за процесс, кто бы ни позвал первым
        (старт слушателя или такт живости); сервис сам держит флаг под замком."""
        if self.__dict__.get("_rekey_booted"):
            return
        self.__dict__["_rekey_booted"] = True
        await self.notes(await asyncio.to_thread(self.services.gateway_rekey_startup))

    async def deliver_rekey(self: Server, slot_id: int) -> bool:
        """link_next слоту, если переход ждёт шлюза (staged/asked) и в этой сессии
        ещё не уходил: сессия упала между asked и ready — шлюз узнает тот же id и
        второй раз не спросит."""
        gwlink = host().gwlink
        sess = self._sessions.get(slot_id)
        if sess is None or not sess.hello:
            return False
        # отзыв, ждавший сессии (сервер вернул прежние, а шлюз мог остаться в «согласии»)
        rid = await asyncio.to_thread(self.services.gateway_rekey_cancel_peek, slot_id)
        if rid and await self.send(slot_id, "link_cancel", {"id": rid}):
            await asyncio.to_thread(self.services.gateway_rekey_cancel_done, slot_id, rid)   # не ушёл — ждёт сессии
        body = await asyncio.to_thread(self.services.gateway_rekey_next_body, slot_id)
        if not body or sess.rekey_sent == body["id"]:
            return False
        sess.rekey_sent = body["id"]
        log.info("канал линка: слоту %s уходят новые ключи линка (%s)", slot_id, body["fp"])
        return await self.send(slot_id, "link_next", body, pad=gwlink.PAD_SNAP)

    def rekey_now(self: Server, slot_id: int) -> bool:
        """`deliver_rekey` из потока исполнителя операции: отправка — в цикле слушателя, поток ждёт
        её итога (не дольше срока отправки с запасом). Цикла нет или он закрыт, позвали из самого
        цикла (ждать себя нельзя), итог не пришёл в срок — `False`: ключи записаны, link_next
        уйдёт доставкой (такт или новая сессия)."""
        loop = self._loop
        if loop is None or loop.is_closed():
            return False
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            loop.call_soon(self.deliver_soon)
            return False
        coro = self.deliver_rekey(slot_id)
        try:
            fut = asyncio.run_coroutine_threadsafe(coro, loop)
        except RuntimeError:                              # цикл закрылся между проверкой и постановкой
            coro.close()
            return False
        try:
            return bool(fut.result(timeout=self.SEND_TIMEOUT + REKEY_WAIT_EXTRA))
        except Exception as e:                            # noqa: BLE001 — срок или отказ отправки: не ушло
            log.info("канал линка: слоту %s новые ключи сейчас не ушли (%s)", slot_id, e)
            return False

    async def rekey_hello(self: Server, slot_id: int, session_key: bytes | None = None) -> bool:
        """Первым шагом hello, до любого слова сервера: в переключении это
        hello новым ключом — переход фиксируется здесь, и шлюз, закрепляющий
        выбор по первому слову, видит уже записанное решение. ВПС ещё не
        переключился — сессия закрывается молча (False): шлюз придёт снова."""
        res = await asyncio.to_thread(self.services.gateway_rekey_hello, slot_id, session_key)
        await self.notes(res.get("notes"))
        return not res.get("hold")

    async def rekey_ack_in(self: Server, slot_id: int, msg: dict[str, Any]) -> None:
        action, notes = await asyncio.to_thread(self.services.gateway_rekey_ack_in, slot_id, msg)
        await self.notes(notes)
        if action != "go":
            return
        # сначала link_go в сокет, потом состояние: не ушёл — ничего не меняется,
        # новая сессия повторит link_next с тем же id, шлюз ответит ready
        if not await self.send(slot_id, "link_go", {"id": str(msg.get("id") or "")}):
            log.warning("канал линка: link_go слоту %s не ушёл — переход ждёт новой сессии", slot_id)
            sess = self._sessions.get(slot_id)
            if sess is not None:
                sess.rekey_sent = ""
            return
        await asyncio.to_thread(self.services.gateway_rekey_go, slot_id)
        asyncio.get_running_loop().create_task(self._rekey_commit_later(slot_id))

    async def _rekey_commit_later(self: Server, slot_id: int) -> None:
        """Через пару секунд после link_go — переключение ВПС; вышло — сессию
        слота рвём своей рукой: TCP по линку переживает down/up интерфейса, а
        фиксация ждёт hello новым ключом."""
        await asyncio.sleep(COMMIT_DELAY)
        before = self._sessions.get(slot_id)              # сессия на прежних ключах — её и рвать
        try:
            switched, notes = await asyncio.to_thread(self.services.gateway_rekey_commit, slot_id)
        except Exception as e:                            # noqa: BLE001
            log.warning("канал линка: переключение ключей слота %s: %s", slot_id, e)
            return
        await self.notes(notes)
        if switched and before is not None and self._sessions.get(slot_id) is before:
            # новую сессию (шлюз пришёл новым ключом, пока шёл commit) не трогаем
            await self._drop(slot_id, record=True)

    async def rekey_done_in(self: Server, slot_id: int, msg: dict[str, Any]) -> None:
        await asyncio.to_thread(self.services.gateway_rekey_done_in, slot_id, msg)

    async def i1_tick(self: Server) -> None:
        """Такт живости: I1 живым линкам — смена ключей без вопроса, по одному
        слоту (план и стадия — домен, rekey_i1.py); link_next — сразу живой сессии."""
        if not hasattr(self.services, "gateway_i1_tick"):
            return
        try:
            started, notes = await asyncio.to_thread(self.services.gateway_i1_tick)
        except Exception as e:                            # noqa: BLE001
            log.warning("канал линка: такт I1 линков: %s", e)
            return
        for slot_id in started:
            await self.deliver_rekey(slot_id)
        await self.notes(notes)

    async def rekey_tick(self: Server) -> None:
        """Такт живости: сутки без решения — link_cancel; 180 с без hello новым
        ключом — прежние ключи."""
        await self.rekey_boot()
        try:
            cancel, notes = await asyncio.to_thread(self.services.gateway_rekey_tick)
        except Exception as e:                            # noqa: BLE001
            log.warning("канал линка: такт смены ключей: %s", e)
            return
        for slot_id, rid in cancel:
            if await self.send(slot_id, "link_cancel", {"id": rid}):
                await asyncio.to_thread(self.services.gateway_rekey_cancel_done, slot_id, rid)   # ушёл — из очереди
        for slot_id in list(self._sessions):
            await self.deliver_rekey(slot_id)             # отзывы после возврата — живым сессиям сразу
        await self.notes(notes)
