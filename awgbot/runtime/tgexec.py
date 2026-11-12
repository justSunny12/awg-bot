"""
tgexec.py — исполнитель канала Telegram (порт `TgExec` модуля agent/channels/telegram)
над ботом и управлением поллингом (runtime/pollctl), и порты модуля над прежним слоем.

Договор канала и порт синхронные, а бот и поллинг — на цикле событий. Мост: вызов из
нити отдаёт корутину циклу и ждёт её не дольше BRIDGE_S; не дождался — корутина
снимается, исход — «не ответил» (`None` / `False`), модуль скажет `unknown` / `retry`.
С нити самого цикла синхронный вызов — отказ сразу (`RuntimeError`): цикл ждал бы
сам себя, и ни одна попытка не прошла бы до срока, а бот всё это время молчал бы.

Корутины моста только говорят с Telegram и трогают память поллинга — записи состояния
в них нет: слово «отвечаю я» модуль пишет портом в своей нити, между двумя вызовами
моста. Но в общий пул нитей цикла они уходят: сессия Bot API разрешает имя сервера
распознавателем aiohttp, а тот зовёт `getaddrinfo` в этом пуле. Нить общего пула, ждущая
мост, занимала бы место, нужное самой корутине, — при пуле в одну нить (одно ядро) или
занятом пуле вызов ждал бы срок моста впустую. Поэтому операции модуля зовут не через
`asyncio.to_thread`, а в своих нитях операций канала (runtime/rsvactions).

`release` и `set_webhook` порта здесь не исполняются: вебхук на своём порту ставит и
снимает сам гостевой экземпляр, а после передачи бота поллинг сам перепроверяет право
и вернётся, если вебхук не встал, — на этом шаг после передачи строит срыв.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import dataclasses
import logging
from datetime import datetime

from awgbot.agent.channels.telegram.model import HookInfo, PeerRef, Ready
from awgbot.agent.channels.telegram.ops import Telegram
from awgbot.agent.kernel.clock import STORE_TZ
from awgbot.runtime import tgsession

log = logging.getLogger(__name__)

# самый долгий запрос Bot API: попытки соединения с паузами и сам запрос (runtime/tgsession)
REQUEST_MAX_S = (tgsession.ATTEMPTS - 1) * (tgsession.CONNECT_S + tgsession.RETRY_PAUSE_S) + tgsession.TOTAL_S
# мост ждёт дольше: передача бота — ещё и остановка поллинга до подтверждающего запроса
BRIDGE_S = REQUEST_MAX_S + 10.0


def _moment(seconds: float) -> str | None:
    if not seconds:
        return None
    return datetime.fromtimestamp(seconds, STORE_TZ).isoformat(timespec="seconds")


def hook_info(raw: dict | None) -> HookInfo | None:
    """Ответ getWebhookInfo поллинга (`pollctl.webhook_info`) — словами порта."""
    if raw is None:
        return None
    return HookInfo(url=str(raw.get("url") or "")[:256], pending=max(0, int(raw.get("pending_update_count") or 0)),
                    error=str(raw.get("last_error_message") or "")[:200],
                    error_at=_moment(float(raw.get("last_error_date") or 0)))


@dataclasses.dataclass(frozen=True)
class Bridge:
    """`TgExec` над ботом и поллингом этого процесса. `why` — чей вопрос getWebhookInfo
    (строка журнала при отказе). `wake()` — не порт: поллинг перепроверяет право, зовут
    с цикла."""
    bot: object
    pc: object | None
    loop: asyncio.AbstractEventLoop | None
    why: str = ""

    def named(self, why: str) -> "Bridge":
        return dataclasses.replace(self, why=why)

    def _guard(self) -> None:
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            return
        if running is self.loop:
            raise RuntimeError("исполнитель канала Telegram позван с нити цикла событий — только из нити")

    def _run(self, coro_fn, fallback):
        loop = self.loop
        if loop is None or loop.is_closed():
            return fallback
        coro = coro_fn()
        try:
            fut = asyncio.run_coroutine_threadsafe(coro, loop)
        except RuntimeError:
            coro.close()
            return fallback
        try:
            return fut.result(BRIDGE_S)
        except concurrent.futures.TimeoutError:
            fut.cancel()
            log.warning("канал Telegram: исполнитель не ответил за %d с — исход не известен", int(BRIDGE_S))
            return fallback
        except concurrent.futures.CancelledError:
            return fallback

    def webhook_info(self) -> HookInfo | None:
        from awgbot.runtime import pollctl
        self._guard()
        if self.bot is None:
            return None
        return hook_info(self._run(lambda: pollctl.webhook_info(self.bot, self.why), None))

    def delete_webhook(self) -> bool:
        self._guard()
        pc = self.pc
        if pc is None:
            return False
        return bool(self._run(lambda: pc.unhook(), False))

    def poll_start(self) -> bool:
        self._guard()
        pc = self.pc
        if pc is None:
            return False

        async def go() -> bool:
            pc.resume()
            return True
        return bool(self._run(go, False))

    def poll_stop(self) -> bool:
        self._guard()
        pc = self.pc
        if pc is None:
            return True                                  # поллинга в процессе нет — останавливать и подтверждать нечего
        return bool(self._run(lambda: pc.release(), False))

    def release(self) -> bool:
        raise NotImplementedError("канал Telegram: «не отвечать совсем» в этом выпуске не исполняется")

    def set_webhook(self, port: int, cert: str) -> bool:
        raise NotImplementedError("канал Telegram: вебхук на своём порту ставит гостевой экземпляр сам")

    def wake(self) -> None:
        if self.pc is not None:
            self.pc.wake()


class SvcPorts:
    """Порты модуля канала над прежним слоем: слово «отвечаю я» — `reserve_set_poll`,
    отметка гостю «ставь вебхук» — закладкой службы хоста."""

    def __init__(self, services) -> None:
        self.services = services

    def mine(self) -> None:
        self.services.reserve_set_poll("mine")

    def allow(self) -> None:
        from awgbot.infra import rsvzone
        rsvzone.guest_put("tg_take", "1")


def channel(executor, services) -> Telegram:
    """Модуль канала над исполнителем и прежним слоем."""
    return Telegram(executor=executor, ports=SvcPorts(services))


def prepare(services) -> Ready:
    """«Принимать можно» гостевому экземпляру на этом сервере — операцией модуля канала
    (бот резерва: в Telegram он за бота основы не ходит, исполнитель не нужен). Отказ
    закладки — `OSError` наверх, как прежде у каждого места. Имя второй стороны модулю
    здесь не нужно (гость у сервера один) и не читается: шаг не делает лишнего запроса
    к базе, которого не делал прежде."""
    return Telegram(ports=SvcPorts(services)).prepare(PeerRef(name=""))
