"""agentsock.py — сокет агента в процессе сервера и шлюза: подъём и остановка.

Слушатель собирает `awgbot.agent.serve` над тем же агентом, которым пользуется
прежний слой (`services.agent`: агент сервера или агент шлюза). Не поднялся (каталог не создать, сокет занят
живым процессом, процесс не root) — служба работает дальше: недоступны только
команды терминала, строка об этом — в журнале. Гостевой экземпляр сокета не
поднимает.
"""
from __future__ import annotations

import asyncio
import logging

from awgbot.common import config

log = logging.getLogger("awgbot.main")

_server = None


async def ensure(services, path: str | None = None) -> bool:
    """Поднять сокет агента, если ещё не поднят. True — слушает."""
    global _server
    if _server is not None:
        return True
    if config.GUEST:
        return False
    target = path or "/run/awg-agent/agent.sock"
    try:
        from awgbot.agent import serve
        from awgbot.runtime import fwterm
        target = path or serve.SOCK
        # фильтр входа — с исполнителем для терминала: сообщения в чат о пробе шлёт процесс службы
        server = await asyncio.to_thread(serve.listener, services.agent, target,   # сборка снимает отпечаток поставки
                                         terminal=fwterm.terminal(services))
        await server.start()
    except Exception as e:                               # noqa: BLE001 — служба без сокета работает, команды терминала — нет
        log.error("сокет агента не поднят (%s): команды терминала, которым он нужен, недоступны", e)
        return False
    _server = server
    log.info("агент слушает %s", target)
    return True


async def shutdown() -> None:
    """Закрыть сокет агента (остановка процесса)."""
    global _server
    server, _server = _server, None
    if server is not None:
        await server.close()
