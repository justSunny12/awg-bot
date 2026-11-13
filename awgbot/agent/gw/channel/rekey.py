"""rekey.py — смена ключей линка на стороне клиента канала: link_next, link_go, link_cancel, link_done, частый такт на время перехода."""
from __future__ import annotations

import asyncio
import contextlib
from typing import TYPE_CHECKING, Any

from awgbot.agent.gw.channel._ports import asked, events_of, host
from awgbot.agent.gw.channel._services import Rec
from awgbot.agent.gw.channel.common import log
from awgbot.agent.kernel.events import Emitter
from awgbot.proto import events as ev
from awgbot.render.gateway import own as _own_words

if TYPE_CHECKING:
    from awgbot.agent.gw.channel._client import Client

REPLACED = _own_words.KEYS_SUPERSEDED
WITHDRAWN = _own_words.KEYS_WITHDRAWN
GO_FAILED = _own_words.KEYS_FAILED

# итог перехода → слова правки приглашения (те же, что у события итога)
EDIT_WORDS = {"superseded": REPLACED, "withdrawn": WITHDRAWN, "expired": _own_words.KEYS_EXPIRED,
              "failed": GO_FAILED, "switched": _own_words.KEYS_SWITCHED}


def say_keys(events: Emitter, said: str) -> None:
    """Итог перехода, который правкой приглашения сказать не вышло, — событием."""
    if said == "superseded":
        events.emit(ev.evt_gateway_link_keys_superseded)
    elif said == "withdrawn":
        events.emit(ev.evt_gateway_link_keys_withdrawn, "cancelled")
    elif said == "expired":
        events.emit(ev.evt_gateway_link_keys_withdrawn, "expired")
    elif said == "failed":
        events.emit(ev.evt_gateway_link_keys_failed)
    elif said == "switched":
        events.emit(ev.evt_gateway_link_keys_switched)


class RekeyMixin:
    async def _rekey_say(self: Client, said: str, msg: Any = None, fp: str = "") -> None:
        """Итог перехода (`EDIT_WORDS`) — правкой сообщения приглашения (если оно
        известно и правится), иначе событием. Каким сообщением бот показал приглашение
        с отпечатком `fp`, помнит хранилище бота (отметка снимается этим итогом)."""
        if not said:
            return
        pkg = host().package                              # крючок правки — на пакете
        try:
            if not msg and fp:
                msg = await asyncio.to_thread(self.services.shown_msg, "link", fp)
            if msg and pkg._edit is not None and await pkg._edit(int(msg[0]), int(msg[1]), EDIT_WORDS[said]):
                return
            await asyncio.to_thread(say_keys, events_of(self.services), said)
        except Exception as e:                            # noqa: BLE001
            log.warning("канал линка: итог смены ключей не ушёл в чат: %s", e)

    async def _rekey_next(self: Client, msg: Rec) -> None:
        """Новые ключи с сервера: проверить, сохранить, спросить человека; сервер
        узнаёт состояние ответом link_ack (asked — ждём человека, declined — отказ)."""
        h = host()
        res = await asyncio.to_thread(self.services.rekey_next_in, msg)
        if res.get("reply"):
            await self._send("link_ack", res["reply"], pad=h.gwlink.PAD_DELTA)
        replaced = res.get("replaced")
        if not replaced and res.get("replaced_fp"):
            # прежнее приглашение бот показал сообщением — его помнит хранилище бота; не показано —
            # говорить «заменено» не о чем
            replaced = await asyncio.to_thread(self.services.shown_msg, "link", res["replaced_fp"])
        if replaced:
            await self._rekey_say("superseded", replaced)
        if res.get("ask"):
            try:
                await asyncio.to_thread(asked, self.services, "link")
            except Exception as e:                        # noqa: BLE001
                log.warning("канал линка: приглашение о ключах линка не показано: %s", e)

    async def send_rekey_answer(self: Client, reply: Rec) -> bool:
        """Ответ человека на приглашение — серверу (ready / declined). Сессии нет —
        сервер повторит link_next с тем же id, и шлюз ответит своим состоянием."""
        if self._writer is None or not reply:
            return False
        return await self._send("link_ack", reply, pad=host().gwlink.PAD_DELTA)

    async def _rekey_go(self: Client, msg: Rec) -> None:
        """link_go: переключение. Вышло — сессия рвётся своей рукой: TCP по
        линку переживает down/up интерфейса, а фиксация на обеих сторонах
        ждёт новой сессии (hello новым ключом; ответ сервера в ней). Не вышло —
        отказ серверу с причиной и итог человеку."""
        res = await asyncio.to_thread(self.services.rekey_go, msg)
        if not res.get("ok"):
            await self._send("link_ack", {"id": str(msg.get("id") or ""), "state": "declined",
                                          "error": str(res.get("error") or "")[:300]}, pad=host().gwlink.PAD_DELTA)
            if res.get("auto"):
                log.warning("канал линка: новые ключи без вопроса не поднялись — вернул прежние")
            elif not res.get("quiet"):                    # устаревший link_go — ничего не трогали
                await self._rekey_say("failed", res.get("msg"), res.get("fp") or "")
            return
        self.rekey_kick()
        if self._writer is not None:
            log.info("канал линка: линк на новых ключах — переподключаюсь")
            with contextlib.suppress(Exception):
                self._writer.close()

    async def _rekey_cancel(self: Client, msg: Rec) -> None:
        res = await asyncio.to_thread(self.services.rekey_cancel, msg)
        if res is not None and res.get("auto"):
            log.info("канал линка: смена ключей без вопроса отозвана сервером AWG")   # запроса человек не видел
        elif res is not None:
            await self._rekey_say("withdrawn", res.get("msg"), res.get("fp") or "")

    async def _rekey_answered(self: Client) -> None:
        """Первое подписанное слово сервера в новой сессии: закрепить выбор ключей
        и сказать об этом серверу и человеку."""
        res = await asyncio.to_thread(self.services.rekey_server_answered)
        if res.get("done"):
            await self._send("link_done", res["done"], pad=host().gwlink.PAD_DELTA)
        await self._rekey_say(res.get("say") or "", res.get("msg"), res.get("fp") or "")

    async def rekey_tick(self: Client) -> None:
        """Такт: срок переключения (90 с) и поиск рабочего конфига (сутки)."""
        res = await asyncio.to_thread(self.services.rekey_tick)
        await self._rekey_say(res.get("say") or "", res.get("msg"), res.get("fp") or "")

    async def rekey_tick_monitor(self: Client) -> None:
        """Такт монитора: переход ведёт свой цикл — второй такт в ту же
        секунду дал бы двойное «вернул прежние»; цикла нет — тикаем сами (и
        поднимаем цикл, если переход идёт)."""
        task = self.__dict__.get("_rekey_task")
        if task is not None and not task.done():
            return
        await self.rekey_tick()
        self.rekey_kick()

    def rekey_stop(self: Client) -> None:
        task = self.__dict__.pop("_rekey_task", None)
        if task is not None and not task.done():
            task.cancel()

    def rekey_kick(self: Client) -> None:
        """Частый такт, пока переход идёт (switched — 10 с, поиск — 30 с): иначе
        срок 90 с проверялся бы тиком монитора раз в 3 минуты, и шлюз
        возвращался бы позже, чем ВПС (180 с)."""
        task = self.__dict__.get("_rekey_task")
        if task is not None and not task.done():
            return
        try:
            self.__dict__["_rekey_task"] = asyncio.get_running_loop().create_task(self._rekey_loop())
        except RuntimeError:
            pass                                          # без цикла (тесты, синхронный вызов) — хватит тика

    async def _rekey_loop(self: Client) -> None:
        while True:
            try:
                every = await asyncio.to_thread(self.services.rekey_tick_every)
            except Exception as e:                        # noqa: BLE001
                log.warning("канал линка: такт смены ключей: %s", e)
                return
            if not every:
                return
            await asyncio.sleep(every)
            try:
                await self.rekey_tick()
            except Exception as e:                        # noqa: BLE001
                log.warning("канал линка: такт смены ключей: %s", e)
