"""
linkclient/ — прежний путь клиента канала ВПС ↔ шлюз и его сборка в процессе агента шлюза.

Части клиента (подключение и hello, отправка, свои списки, фиды и документ,
разбор входящих, смена ключей линка, аплинк, копия настроек, бэкап сервера
через шлюз, набор обновлений, сопряжение) — в `awgbot/agent/gw/channel/`; там же —
устройство канала. Здесь — то, что держит процесс: класс клиента из частей,
единственный экземпляр (`_client` читают бот, гостевой канал и тесты), крючки
бота (`set_notify`, `set_ask`, `set_edit` — их ставит вход), адрес и порт
сервера и задержки переподключения (их подменяют тесты), подъём и такты
(`ensure`, `on_tick`, `poke`, `own_changed`, `services_changed`), ответы
человека серверу и передача бэкапа. Модули прежнего слоя, которые части агента
импортировать не могут, отдаются им отсюда при подъёме пакета — самими
модулями или переходниками, берущими модуль при вызове, как прежде.

Прежние пути частей (`awgbot.runtime.linkclient.upd` и другие) — те же
модули, что в `awgbot/agent/gw/channel/`, а не копии: подмены атрибутов
модуля (`upd.PAUSE_S`, `upd.svc_busy_wait`) доходят до кода.
"""
from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import logging
import random          # noqa: F401 — пауза обновления по каналу (upd) — через пакет: её подменяют тесты
import sys
import time

from awgbot.common import config
from awgbot.domain.backup import relay as _backup_relay
from awgbot.util import backoff, bundlecrypt, gwlink, pairproto
from awgbot.agent.gw.channel import _ports

from .common import DEFAULT_PORT, SEND_TIMEOUT, _BACKOFF
from .session import SessionMixin
from .outbox import OutboxMixin
from .feeds import FeedsMixin
from .dispatch import DispatchMixin
from .rekey import RekeyMixin
from .uplink import UplinkMixin
from .keep import KeepMixin
from .relay import RelayMixin
from .upd import UpdMixin
from .join import JoinMixin

log = logging.getLogger(__name__)


def enabled() -> bool:
    """Каналу есть по чему ехать: конфиг линка на месте (из него — ключ подписи)."""
    import os
    return os.path.isfile(config.GW_LINK_CONF)


def server_port() -> int:
    """Порт канала: идёт сопряжение — из файла сопряжения (токен этого
    сервера: у шлюза, подключённого раньше, юнит обвязки ещё прежний);
    иначе — из юнита обвязки."""
    from awgbot.infra import gwguard
    from awgbot.domain.gateway.join import JOIN_FILE
    from awgbot.util import jsonfile
    st = jsonfile.read_dict(JOIN_FILE)
    try:
        # только живое сопряжение (или доведённое, до join_done_ok): файл
        # закрытого (refused) — не про порт этого сервера
        port = int(st.get("channel_port") or 0) if st.get("state") in ("pairing", "accepted", "linked",
                                                                         "done") else 0
        if 0 < port < 65536:
            return port
    except (ValueError, TypeError):
        pass
    raw = gwguard.unit_env("LINK_CHANNEL_PORT")
    if raw.isdigit():
        return int(raw)
    return DEFAULT_PORT


def server_address() -> str:
    """Адрес ВПС в /30 линка: наш адрес спрашиваем у ядра (`iface.live_addrs`
    у службы хоста), второй считается однозначно. Ядро достовернее конфига —
    его могли и не применить. Служба хоста не ответила — адреса не узнали:
    пусто, как и при неподнятом линке, клиент подождёт следующей попытки.
    Гостевой экземпляр к службе хоста не ходит: канал шлюза — не его роль."""
    if config.GUEST:
        return ""
    from awgbot.infra import coreclient
    from awgbot.proto.errors import RemoteError
    try:
        addrs = coreclient.iface().live_addrs(config.GW_LINK_IF)
    except (RemoteError, ValueError) as e:
        log.debug("адрес линка %s не узнан: %s", config.GW_LINK_IF, e)
        return ""
    for tok in addrs:
        try:
            iface = ipaddress.ip_interface(tok)
        except ValueError:
            continue
        if iface.network.prefixlen != 30:
            return ""
        peers = [h for h in iface.network.hosts() if h != iface.ip]
        return str(peers[0]) if peers else ""
    return ""



class LinkClient(SessionMixin, OutboxMixin, FeedsMixin, DispatchMixin, RekeyMixin, UplinkMixin, KeepMixin,
                 RelayMixin, UpdMixin, JoinMixin):
    """Клиент канала на шлюзе — собирается из частей пакета (см. шапку)."""


_client: LinkClient | None = None
_conf_gone_since: float | None = None   # с какого момента (monotonic) нет конфига линка при живом клиенте
CONF_GONE_STOP = 600                    # столько без конфига линка — снятие, а не перезапись: клиента гасим
_notify = None
_ask = None
_edit = None
def set_edit(fn) -> None:
    """Крючок правки (async fn(chat_id, message_id, text) -> bool): итог смены
    ключей и отзыв правят само сообщение приглашения. Ставит main."""
    global _edit
    _edit = fn


def set_ask(fn) -> None:
    """Крючок вопроса человеку (async fn(section)): документ с сервера принёс
    почту или аплинк, отличные от стоящих, ключи линка или настройки шлюза
    с сервера — показать вопрос живым меню."""
    global _ask
    _ask = fn


def set_notify(fn) -> None:
    """Корутина `fn(text, *, silent=False)` — отправить человеку в чат агента
    (silent — без звука). Ставит main: у клиента канала своего бота нет."""
    global _notify
    _notify = fn


def ensure(services) -> LinkClient | None:
    """Поднять клиента, когда есть конфиг линка. Роль client сюда не ходит.
    Юнит обвязки канал не выключает: запущенный клиент живёт до конца процесса,
    а без конфига линка новый не заводится — подписать hello ему нечем."""
    global _client
    if config.ROLE != "gateway":
        return None
    if not enabled():
        return None
    if _client is None:
        _client = LinkClient(services)
        _client.rekey_kick()                              # перезапуск посреди перехода — частый такт сразу
    _client.start()
    return _client


def role() -> str:
    """active | standby | "" — что последним сообщил сервер."""
    if _client is None:
        return ""
    try:
        return _client.services.link_role()
    except Exception:                                     # noqa: BLE001
        return ""


def online() -> bool:
    """Сессия с ВПС сейчас открыта. Без сети: просто состояние объекта."""
    return _client is not None and _client._writer is not None


def view() -> dict:
    """Состояние канала для текстов панели одним словарём: открыта ли сессия,
    роль по последнему слову сервера."""
    on = online()
    return {"online": on, "role": role() if on else ""}


async def on_tick(services) -> None:
    """После тика монитора: отправить дельту, если что-то действительно
    изменилось. Зовётся из задачи планировщика, а не своим расписанием —
    своего расписания у канала нет по замыслу.

    Здесь же — переподключение по восстановлению линка. Жёсткий ребут ВПС не
    шлёт FIN, а агент в простое сам ничего не отправляет и RST не получит:
    сессия висела бы «открытой» днями, подавляя своё скачивание фидов. Линк
    лёг и поднялся — значит, прежней сессии на той стороне нет наверняка;
    рвём и подключаемся заново. Ноль пакетов сверх того, что и так идёт."""
    if await _retire_without_conf():
        return
    client = ensure(services)
    if client is None:
        return
    try:
        st = services.cached_status(24 * 3600)
        link_ok = bool(st is not None and services.link_ok(st))
    except Exception:                                     # noqa: BLE001
        link_ok = None
    if link_ok is not None:
        was = client._link_ok
        client._link_ok = link_ok
        if was is False and link_ok:
            if client._writer is not None:
                log.info("канал линка: линк восстановился — переподключаюсь")
                with contextlib.suppress(Exception):
                    client._writer.close()
                return
            client._wake.set()                            # бэкофф спит — будим, шаг с нуля
    await client.push()
    for step in (client.retry_peer_services, client.own_tick, client.rekey_tick_monitor, client.uplink_tick,
                 client.keep_tick):
        try:
            await step()
        except Exception as e:                            # noqa: BLE001
            log.warning("канал линка: %s на тике не прошёл: %s", step.__name__, e)


async def _retire_without_conf() -> bool:
    """Конфиг линка пропал при живом клиенте. Мгновение — это перезапись
    (файл конфигурации, документ с сервера): сессию не трогаем. Дольше
    CONF_GONE_STOP — обвязку сняли (--rollback, снятие шлюза): клиент гасится
    и не стучится в несуществующий линк до конца процесса. True — погашен."""
    global _client, _conf_gone_since
    if config.ROLE != "gateway" or enabled() or _client is None:
        _conf_gone_since = None
        return False
    now = time.monotonic()
    if _conf_gone_since is None:
        _conf_gone_since = now
        return False
    if now - _conf_gone_since < CONF_GONE_STOP:
        return False
    log.info("канал линка: конфига линка нет %d мин — обвязку сняли, клиент канала гашу",
             int((now - _conf_gone_since) // 60))
    client, _client, _conf_gone_since = _client, None, None
    task = client.__dict__.get("_rekey_task")
    if task is not None and not task.done():
        log.info("канал линка: смена ключей линка не завершена — её такт снят вместе с клиентом")
    client.rekey_stop()                                   # частый такт перехода иначе жил бы без клиента
    if client._writer is not None:
        with contextlib.suppress(Exception):
            client._writer.close()
    await client.stop()
    return True


async def poke(services) -> None:
    """После операции из чата агента («🚑 Восстановить»): поднять клиента, если
    его ещё нет, и сразу отправить дельту — человек ждёт результата на сервере
    AWG сейчас, а не через тик. Заодно — внеочередной обзор сервисов: прогон
    обвязки мог включить или выключить доступ между подсетями."""
    client = ensure(services)
    if client is not None:
        with contextlib.suppress(Exception):
            await client.push()
        # обвязку переставили — файлы своих списков могли лечь: канон, отвергнутый «файлов нет»,
        # шлюз просит снова сейчас, а не тактом монитора
        try:
            await client.own_tick()
        except Exception as e:                            # noqa: BLE001
            log.warning("канал линка: свои списки после восстановления не сверены: %s", e)
    try:
        await services_changed(services)
    except Exception as e:                                # noqa: BLE001
        log.warning("канал линка: внеочередной обзор SMB не прошёл: %s", e)


def _live_client() -> "LinkClient | None":
    """Клиент с открытой сессией — или None."""
    client = _client
    return client if client is not None and client._writer is not None else None


async def own_changed(services) -> bool:
    """Кнопка своих списков в чате агента: сверка сразу и правки серверу, если
    канал жив; нет — уйдут при подключении. Всё, что человек сделал руками,
    уходит по каналу немедленно. True — сверка нашла
    новые правки (неотправленные прежние тоже уходят, но хвост в чате — только
    за новые)."""
    reconcile = services.own_reconcile
    client = _client
    if client is not None:
        async with client._own_lock:
            changed = await asyncio.to_thread(reconcile)
    else:
        changed = await asyncio.to_thread(reconcile)
    live = _live_client()                                 # клиент мог появиться во время сверки
    if live is not None and (changed or await asyncio.to_thread(services.own_unsent)):
        await live.push_own()
    return changed


async def services_changed(services) -> None:
    """Задача обзора: изменился свой список
    — отправить серверу, если канал жив; нет — уйдёт целиком при подключении."""
    changed = await asyncio.to_thread(services.services_scan)
    client = _live_client()
    if changed and client is not None:
        await client.push_services()


async def shutdown() -> None:
    global _client
    if _client is not None:
        _client.rekey_stop()                              # частый такт перехода — вместе с клиентом
        await _client.stop()
        _client = None


__all__ = ["LinkClient", "DEFAULT_PORT", "SEND_TIMEOUT", "_BACKOFF", "enabled", "server_port", "server_address",
           "set_notify", "set_ask", "set_edit", "_edit", "report_cfg_answer", "report_rekey_answer", "report_keep_answer", "relay_backup", "relay_reserve", "relay_release", "_ask", "ensure", "role", "online", "view", "on_tick", "poke", "own_changed",
           "services_changed", "shutdown", "asyncio", "random", "gwlink"]


async def report_cfg_answer(services, answer: dict) -> None:
    """Человек ответил на вопрос документа: ответ серверу — сразу, если сессия
    открыта, иначе из очереди первым сообщением новой сессии."""
    ack = await asyncio.to_thread(services.cfg_answer_ack, answer)
    if not ack:
        return
    await asyncio.to_thread(services.cfg_ack_pending_put, ack)
    if _client is not None and _client._writer is not None:
        await _client.flush_cfg_ack()


async def report_rekey_answer(services, accept: bool) -> dict | None:
    """Человек ответил на приглашение о ключах линка: состояние перехода и ответ
    серверу (если сессия открыта; иначе сервер повторит link_next с тем же id
    при переподключении, и шлюз ответит своим состоянием)."""
    reply = await asyncio.to_thread(services.rekey_answer, accept)
    if reply and _client is not None:
        await _client.send_rekey_answer(reply)
    return reply



_relay_busy = False                     # идёт передача бэкапа серверу: одна за раз


def relay_reserve() -> bool:
    """Занять передачу бэкапа (синхронно, до первого await вызывающего): занято —
    False, второй файл ждёт итога первого."""
    global _relay_busy
    if _relay_busy:
        return False
    _relay_busy = True
    return True


def relay_release() -> None:
    global _relay_busy
    _relay_busy = False


async def relay_backup(blob: bytes, name: str) -> dict:
    """Бэкап сервера из чата бота шлюза — серверу по каналу (linkclient/relay).
    Клиента нет — сервер не на связи."""
    if _client is None:
        return {"ok": False, "why": "offline", "error": ""}
    return await _client.send_backup(blob, name)


async def report_keep_answer(services, accept: bool) -> dict:
    """Человек ответил на вопрос о настройках из бэкапа: применить (или нет) и
    отправить серверу свой блок — сразу, если сессия открыта; иначе при
    следующей (сервер, получив прежний отпечаток, спросит; на тот же блок агент
    ответит своим без вопроса)."""
    res = await asyncio.to_thread(services.keep_answer, accept)
    if res.get("ok") and not res.get("error") and _client is not None and _client._writer is not None:
        _client._keep_ready = True
        await _client.keep_push(force=True)
    return res


# ── части клиента — модули прежнего слоя ─────────────────────────────────────
# Модули, которые части брали в теле функции, берутся при вызове и здесь, как
# прежде: порядок импортов процесса не меняется, подмены атрибутов их модулей
# в тестах доходят до тела.

class _Marks:
    """Отметки сторожа обновления: жизнь агента и окно сторожа."""

    @staticmethod
    def mark_alive(reason: str) -> bool:
        from awgbot.domain.selfupdate.marks import mark_alive
        return mark_alive(reason)

    @staticmethod
    def guard_minutes() -> int:
        from awgbot.domain.selfupdate.marks import guard_minutes
        return guard_minutes()


class _Fleet:
    """Строки набора в чат бота шлюза и срок «занят» команды обновления."""

    @staticmethod
    def agent_update_failed(*args, **kwargs) -> str:
        from awgbot.domain.notices import fleet as notes_
        return notes_.agent_update_failed(*args, **kwargs)

    @staticmethod
    def agent_reverted(prev: str, tag: str) -> str:
        from awgbot.domain.notices import fleet as notes_
        return notes_.agent_reverted(prev, tag)

    @staticmethod
    def busy_wait_s() -> int:
        from awgbot.domain.gateway.upd import BUSY_WAIT_S
        return BUSY_WAIT_S


class _Texts:
    @staticmethod
    def stale_finisher(head: str, original: str) -> str:
        from awgbot.bot.texts.common import stale_finisher
        return stale_finisher(head, original)


class _Guest:
    """Действия гостевого канала шлюза — модулем при вызове, как прежде."""

    @staticmethod
    async def run_actions(services, actions) -> None:
        from awgbot.runtime import guestlink
        await guestlink.run_actions(services, actions)


# частям — модули прежнего слоя и сам этот пакет (крючки бота, адрес, порт,
# задержки и клиент процесса читаются с него в момент вызова: их ставит вход
# и подменяют тесты)
_ports.wire(_ports.Host(gwlink=gwlink, config=config, backoff=backoff, keys=bundlecrypt, pair=pairproto,
                        relay=_backup_relay, marks=_Marks(), fleet=_Fleet(), texts=_Texts(), guest=_Guest(),
                        package=sys.modules[__name__]))
