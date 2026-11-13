"""gwrelay.py — ответ серверу сразу после ответа на вопрос или восстановления с терминала шлюза.

Операции договора шлюза, позванные по сокету агента, исполняет поток исполнителя
сокета, а клиент канала живёт в цикле событий процесса. Порт `Relay` модуля шлюза
ставит отправку в этот цикл и её не ждёт. Отправка та же, что после ответа в чате
бота шлюза (`runtime/linkclient`: `report_cfg_answer`, `report_rekey_answer`,
`report_keep_answer`, `poke`), и с теми же условиями: сессия открыта — уходит
сейчас; нет — ответ на документ ждёт в очереди первым словом новой сессии, ответ о
ключах линка — повтора приглашения сервером, свой блок настроек — ответа сервера на
hello. После показа ждущих событий в терминале — дельта снимка (число ждущих в нём
сменилось); сессии нет — новая начнётся с полного снимка.

Цикл называет вход шлюза (`bind`) рядом с подъёмом сокета агента и снимает при
остановке (`unbind`); не назван (сокета нет, сборка в тесте модуля) — порт ничего
не делает, и ответ остаётся в очереди, как без него.
"""
from __future__ import annotations

import asyncio
import logging
from concurrent.futures import Future
from typing import Any, Callable, Coroutine

log = logging.getLogger(__name__)

_loop: asyncio.AbstractEventLoop | None = None


def bind(loop: asyncio.AbstractEventLoop) -> None:
    """Цикл событий процесса шлюза — тот, где живёт клиент канала."""
    global _loop
    _loop = loop


def unbind() -> None:
    global _loop
    _loop = None


def _soon(what: str, make: Callable[[], Coroutine[Any, Any, None]]) -> Future | None:
    """Поставить отправку в цикл процесса; цикла нет или он закрыт — ничего."""
    loop = _loop
    if loop is None or loop.is_closed():
        return None
    coro = make()
    try:
        fut = asyncio.run_coroutine_threadsafe(coro, loop)
    except RuntimeError as e:                             # цикл закрылся между проверкой и постановкой
        coro.close()
        log.debug("канал линка: %s после команды терминала не поставлен: %s", what, e)
        return None
    fut.add_done_callback(lambda f: _done(what, f))
    return fut


def _done(what: str, fut: Future) -> None:
    if fut.cancelled():
        return
    e = fut.exception()
    if e is not None:
        log.warning("канал линка: %s после команды терминала не ушёл: %s", what, e)


def _client() -> Any:
    from awgbot.runtime import linkclient
    return linkclient._client


async def _cfg_ack() -> None:
    client = _client()
    if client is not None and client._writer is not None:
        await client.flush_cfg_ack()


async def _link_ack(reply: dict) -> None:
    client = _client()
    if client is not None:
        await client.send_rekey_answer(reply)


async def _keep_push() -> None:
    client = _client()
    if client is not None and client._writer is not None:
        client._keep_ready = True
        await client.keep_push(force=True)


async def _snapshot() -> None:
    client = _client()
    if client is not None and client._writer is not None:
        await client.push()


async def _poke(services: Any) -> None:
    from awgbot.runtime import linkclient
    await linkclient.poke(services)


class Relay:
    """Порт `Relay` модуля шлюза над клиентом канала этого процесса."""

    def __init__(self, services: Any) -> None:
        self._services = services

    def cfg_ack(self) -> None:
        _soon("ответ на документ", _cfg_ack)

    def link_ack(self, reply: dict) -> None:
        _soon("ответ о ключах линка", lambda: _link_ack(reply))

    def keep_push(self) -> None:
        _soon("свой блок настроек", _keep_push)

    def repaired(self) -> None:
        _soon("снимок после восстановления", lambda: _poke(self._services))

    def snapshot(self) -> None:
        _soon("снимок после показа ждущих событий", _snapshot)
