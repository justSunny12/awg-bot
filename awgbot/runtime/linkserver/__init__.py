"""
linkserver/ — прежний путь слушателя канала сервер ↔ шлюз и его сборка в процессе бота сервера AWG.

Части слушателя (сессии, разбор входящих, доставки, смена ключей линка,
резервная копия через шлюз, сопряжение, набор обновлений) — в
`awgbot/agent/slots/channel/`; там же — устройство канала. Здесь — то, что
держит процесс: класс слушателя из частей, единственный экземпляр (`_server`
читают бот и резерв), крючки main (`set_on_*`), порт и адреса линка (их
подменяют тесты), подъём и такты (`ensure`, `liveness_tick`, `join_job`,
`monitor_tick`). Модули прежнего слоя, которые части агента импортировать не
могут, отдаются им отсюда при подъёме пакета — самими модулями.

Прежние пути частей (`awgbot.runtime.linkserver.upd` и другие) — те же
модули, что в `awgbot/agent/slots/channel/`, а не копии: подмены атрибутов
модуля, замки и крючки (`upd._on_fleet`) одни на оба пути.
"""
from __future__ import annotations

import asyncio
import logging
import sys

from awgbot.common import config, settings
from awgbot.domain.backup import relay as _backup_relay
from awgbot.util import gwlink, pairproto
from awgbot.agent.slots.channel import _ports

from .common import HELLO_TIMEOUT, _Session
from .session import SessionMixin
from .inbound import InboundMixin
from .deliver import DeliverMixin
from .rekey import RekeyMixin
from .relay import RelayMixin
from .join import JoinMixin

log = logging.getLogger(__name__)

DEFAULT_PORT = gwlink.DEFAULT_PORT




def channel_port() -> int:
    """Порт слушателя — из общего места (gwlink); своё имя оставлено, чтобы
    тесты подменяли порт слушателю, не трогая бандл и сторож."""
    return gwlink.channel_port()


def vps_address(link_cidr: str) -> str:
    """Адрес ВПС в /30 линка — первый хост, как его считает скрипт линка."""
    return gwlink.link_hosts(link_cidr)[0]


def gw_address(link_cidr: str) -> str:
    """Адрес шлюза в /30 линка — второй хост."""
    return gwlink.link_hosts(link_cidr)[1]



class LinkServer(SessionMixin, InboundMixin, DeliverMixin, RekeyMixin, RelayMixin, JoinMixin):
    """По серверу на адрес линка, по сессии на слот — собирается из частей пакета."""


# ── единственный экземпляр на процесс ────────────────────────────────────────

_server: LinkServer | None = None


_on_installed = None
_on_restore = None
_on_join = None


def set_on_join(fn) -> None:
    """Сообщение подключения шлюза (async fn(event, st, extra)): шлюз
    подключился, заново, с двух адресов, срок вышел. Ставит main."""
    global _on_join
    _on_join = fn


async def join_accepted(slot: int) -> None:
    """Код верный (из чата): секреты и новые ключи — живой сессии сопряжения."""
    if _server is not None:
        await _server.join_accepted(int(slot))


async def join_wrong(slot: int, left: int) -> None:
    if _server is not None:
        await _server.join_wrong(int(slot), int(left))


async def join_close(services, slot: int, why: str) -> str:
    """Отказ шлюзу и интерфейс под токен прочь — сразу. "" — сделано,
    иначе причина (возврат повторит такт)."""
    if _server is not None:
        return await _server.join_close(int(slot), why)
    return await asyncio.to_thread(services.gwjoin_revert, int(slot), why) or ""
_on_notes = None


def set_on_notes(fn) -> None:
    """Уведомления админу о событиях канала (смена ключей линка): async fn(notes)."""
    global _on_notes
    _on_notes = fn


def set_on_restore(fn) -> None:
    """Бэкап сервера из чата бота шлюза собран (async fn(slot_id, blob, name) ->
    «» — принят и вопрос задан в чате бота сервера, иначе причина отказа для
    чата бота шлюза). Ставит main: у слушателя канала своего бота нет."""
    global _on_restore
    _on_restore = fn


def set_on_installed(fn) -> None:
    """Корутина `fn(slot_id)` — сказать админу, что новый шлюз настроен и на
    связи (вид `installed` от агента). Ставит main: у слушателя канала своего
    бота нет."""
    global _on_installed
    _on_installed = fn


async def ensure(services) -> LinkServer | None:
    """Поднять/перевесить слушатели. Роль gateway сюда не заходит вовсе.
    Сессии прошлого процесса сбрасывает старт бота (main, до поллинга)."""
    global _server
    if config.ROLE == "gateway":
        return None
    if _server is None:
        _server = LinkServer(services)
    _server._loop = asyncio.get_running_loop()
    # до слушателей: посреди переключения ключей сервер не знает, что стало со
    # шлюзом, — прежние ключи на место (шлюз найдёт их поиском)
    await _server.rekey_boot()
    await _server.ensure()
    await _server.deliver_all()
    return _server


async def join_job(services) -> None:
    """Своё задание сопряжений (30 с с джиттером, без условия маршрутизации):
    пока команда подключения жива — слушатель на адресе линка и срок (час:
    интерфейс под токен прочь сразу); сопряжений нет — выход сразу."""
    global _server
    if config.ROLE == "gateway" or not hasattr(services, "gwjoin_all"):
        return
    if not await asyncio.to_thread(services.gwjoin_all):
        return
    if _server is None:
        _server = LinkServer(services)
        _server._loop = asyncio.get_running_loop()
    await _server.ensure()
    await _server.join_tick()


async def liveness_tick(services) -> None:
    """Такт живости (30 с): слушатели по слотам, мёртвые сессии долой, роль —
    и только каждый четвёртый такт полная сверка доставки в отдельной задаче:
    ~20 запросов к БД на сессию каждые 30 с ради редкого расхождения — лишнее.
    На тех же тактах — время «последний раз на связи» живых сессий; каждый
    такт — такт набора обновлений (шаг шлюза, пропавшего посреди обновления,
    повторы догона)."""
    global _server
    if config.ROLE == "gateway":
        return
    if _server is None:
        _server = LinkServer(services)
    await _server.rekey_boot()                            # такт может опередить старт слушателя
    await _server.ensure()
    await _server.sweep_dead()
    await _server.send_roles()
    await _server.rekey_tick()
    await _server.i1_tick()
    if hasattr(services, "restore_wait_tick"):
        # после восстановления: кто не вышел на связь за срок — одно уведомление
        notes = await asyncio.to_thread(services.restore_wait_tick)
        if notes and _on_notes is not None:
            try:
                await _on_notes(list(notes))
            except Exception as e:                        # noqa: BLE001
                log.warning("канал линка: уведомления после восстановления не ушли: %s", e)
    n = _server.__dict__.get("_ticks", 0) + 1
    _server.__dict__["_ticks"] = n
    if n % 4 == 0:
        _server.deliver_soon()
        # «последний раз на связи» — правда и для живой сессии (~2 минуты)
        live = [sid for sid, s in _server._sessions.items() if s.hello]
        if live and hasattr(services, "gwlink_seen_touch"):
            try:
                await asyncio.to_thread(services.gwlink_seen_touch, live)
            except Exception as e:                        # noqa: BLE001
                log.warning("канал линка: время связи не записано: %s", e)


async def monitor_tick(services) -> None:
    """Тик монитора (минуты): полная сверка доставки отдельной задачей."""
    if config.ROLE == "gateway" or _server is None:
        return
    _server.deliver_soon()


def current() -> LinkServer | None:
    return _server


async def shutdown() -> None:
    global _server
    if _server is not None:
        await _server.stop()
        _server = None


class _Routing:
    """Возраст рукопожатия линка — фасадом маршрутизации; модуль берётся при
    вызове, как прежде (такт живости импортировал его в теле)."""

    @staticmethod
    def link_handshake_age(iface: str = ""):
        from awgbot.infra import routing
        return routing.link_handshake_age(iface)


class _Reserve:
    """Действия резерва по слову своего шлюза; модуль — при вызове, как прежде."""

    @staticmethod
    async def run(actions) -> None:
        from awgbot.runtime import rsvactions
        await rsvactions.run(actions)


# частям — модули прежнего слоя и сам этот пакет (крючки, порт, адреса, слушатель
# процесса читаются с него в момент вызова: их ставит main и подменяют тесты)
_ports.wire(_ports.Host(gwlink=gwlink, config=config, settings=settings, relay=_backup_relay, pair=pairproto,
                        routing=_Routing(), reserve=_Reserve(), package=sys.modules[__name__]))

from .upd import set_on_fleet  # noqa: E402

__all__ = ["set_on_fleet", "set_on_notes", "_on_notes", "LinkServer", "HELLO_TIMEOUT", "DEFAULT_PORT", "_Session", "channel_port", "vps_address", "gw_address",
           "set_on_installed", "ensure", "liveness_tick", "monitor_tick", "current", "shutdown"]
