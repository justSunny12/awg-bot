"""
pairlink/ — канал пары серверов AWG внутри линка пары (части: common — сессия,
ключ, адреса; server — сторона пригласившего (слушатель); client — сторона
принявшего (подключение с отступом); inbound — разбор обычной сессии).

Слушает пригласивший на своём адресе в /30 линка пары, подключается принявший
— так же, как канал шлюзов: слушатель только на адресе линка, публичный адрес
порт канала не показывает. Конверт — `util/gwlink` (подпись, нонсы, добивка)
со своим доменом ключа (`util/pairproto`): до сопряжения ключ — из закрытого
ключа стороны принявшего (он в приглашении), после — из PSK линка.

В простое прикладных сообщений нет: `st` — по смене и в начале сессии,
`ping` — только по подозрению (живость — keepalive линка, `services/reserve/liveness`).
TCP-keepalive ядра на сокете — как у канала шлюзов.

Крючки main: `set_on_event` — события сопряжения в чат (правка живого
сообщения), `set_on_notes` — уведомления домена, `attach_steps` — шаги канала
действиям модуля резерва агента (`steps`; первый подъём ставит их и сам).
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import time

from .common import DEFAULT_PORT, channel_port, pair_hosts

log = logging.getLogger(__name__)

_on_event = None
_on_notes = None
_link = None          # PairServer | PairClient | None

# «Дорогие» слова: их не повторяет такт (переход автомата переезда, отказ, взгляд
# голосующего по смене) — не ушедшее ждёт следующей сессии, последнее значение вида
# выигрывает; старше OUTBOX_TTL_S — не шлётся (обработчики второй стороны сверяют
# шаг, но слово прежнего эпизода новому не нужно)
OUTBOX_KINDS = frozenset({"down", "taken", "ask_no", "evict", "relay", "qview"})
OUTBOX_TTL_S = 120.0
_outbox: dict[str, tuple[dict | None, float]] = {}


def set_on_event(fn) -> None:
    global _on_event
    _on_event = fn


def set_on_notes(fn) -> None:
    global _on_notes
    _on_notes = fn


def online() -> bool:
    return bool(_link is not None and _link.online)


def attach_steps(services) -> None:
    """Шаги канала — действиям модуля резерва агента: порт `pair_steps` на сервисах, в этом цикле
    событий (звать из цикла процесса)."""
    import sys

    from .steps import Steps
    services.pair_steps = Steps(sys.modules[__name__], services, asyncio.get_running_loop())


async def ensure(services) -> None:
    """Поднять нужную сторону по роли в паре (или в сопряжении): слушатель у
    пригласившего, клиент у принявшего; роли нет — снять."""
    global _link
    if getattr(services, "pair_steps", None) is None:
        attach_steps(services)
    role = await asyncio.to_thread(services.reserve_link_role)
    want = {"inviter": "server", "acceptor": "client", "": ""}[role]
    have = "" if _link is None else ("server" if hasattr(_link, "ensure") else "client")
    if have and have != want:
        with contextlib.suppress(Exception):
            await _link.stop()
        _link = None
        _outbox.clear()                                   # роль сменилась (пара снята, новая): слова прежней — не ей
    if want == "server":
        if _link is None:
            from .server import PairServer
            _link = PairServer(services)
        await _link.ensure()
    elif want == "client":
        if _link is not None and _link.dead:
            # прежнее сопряжение кончилось отказом, а роль снова «принявший» — новое
            # принятие (в ту же минуту, до такта): цикл прежнего клиента вышел насовсем
            with contextlib.suppress(Exception):
                await _link.stop()
            _link = None
        if _link is None:
            from .client import PairClient
            _link = PairClient(services)
        _link.start()


async def shutdown() -> None:
    """Канал пары — стоп (пара снята, процесс завершается): неушедшие слова — прочь вместе с ним,
    первая сессия следующей пары их не получит."""
    global _link
    if _link is not None:
        with contextlib.suppress(Exception):
            await _link.stop()
        _link = None
    _outbox.clear()


async def send(kind: str, body: dict | None = None) -> bool:
    """Одно слово второй стороне — единственная точка отправки слов канала пары (кроме ответов
    и первого `st`, которые сессия шлёт сама). Второй стороне без новой формы канала слова из
    перечня молчания не уходят, а вызывающему — «ушло» (`send` стороны, `withheld`)."""
    ok = bool(_link is not None and await _link.send(kind, body))
    if kind in OUTBOX_KINDS:
        if ok:
            _outbox.pop(kind, None)
        else:
            _outbox[kind] = (body, time.monotonic())
            log.info("канал пары: «%s» ждёт следующей сессии", kind)
    return ok


async def flush_outbox() -> None:
    """Сессия открыта и своё st ушло: не ушедшие «дорогие» слова — следом."""
    now = time.monotonic()
    for kind, (body, at) in list(_outbox.items()):
        if _outbox.get(kind, (None, -1.0))[1] != at:
            continue                                      # заменено свежим, пока слали предыдущие
        _outbox.pop(kind, None)
        if now - at > OUTBOX_TTL_S:
            log.info("канал пары: «%s» не ушло за %d с — снято", kind, int(OUTBOX_TTL_S))
            continue
        if not await send(kind, body):
            cur = _outbox.get(kind)
            if cur is not None and cur[0] is body:
                _outbox[kind] = (body, at)                # сессия снова кончилась: слово в очереди, возраст — прежний
            return


async def send_package(built: dict) -> bool:
    """Пакет частями: pkg{gen, fp, i, n, blob, jrn?, mf, db_size}; False — сессии нет или обрыв."""
    from awgbot.util import pairproto
    parts = pairproto.chunks(str(built["blob"]))
    for i, blob in enumerate(parts):
        body = {"gen": int(built["gen"]), "fp": str(built["fp"]), "i": i, "n": len(parts), "blob": blob}
        if built.get("jrn"):
            body["jrn"] = dict(built["jrn"])                  # снимок журнала: что в нём учтено (открыто)
        if built.get("mf"):
            body["mf"] = str(built["mf"])                     # отпечаток `M` пакета: с ним резерв сверяет ящики
        if built.get("db_size"):
            body["db_size"] = int(built["db_size"])           # размер базы (несжатой): по нему резерв ставит потолки зоны
        ok = await send("pkg", body)
        if not ok:
            return False
    return True


async def send_released(built: dict) -> bool:
    """Реплика при передаче бота частями: released{gen, i, n, blob}; пустой blob — одна часть.
    С журналом — `epoch`, `last` и, если сборщик его назвал, `unmoved` (решает, класть ли, он)."""
    from awgbot.util import pairproto
    parts = pairproto.chunks(str(built.get("blob") or "")) or [""]
    jrn = {k: int(built[k]) for k in ("epoch", "last", "unmoved") if built.get(k) is not None}   # журнал: без реплики
    for i, blob in enumerate(parts):
        if not await send("released", {"gen": int(built.get("gen") or 0), "i": i, "n": len(parts), "blob": blob, **jrn}):
            return False
    return True


async def pair_accepted() -> None:
    if _link is not None and hasattr(_link, "pair_accepted"):
        await _link.pair_accepted()


async def pair_wrong(left: int) -> None:
    if _link is not None and hasattr(_link, "pair_wrong"):
        await _link.pair_wrong(left)


async def pair_close(why: str, notify: bool = False) -> None:
    if _link is not None and hasattr(_link, "pair_close"):
        await _link.pair_close(why, notify=notify)


def wake() -> None:
    if _link is not None and hasattr(_link, "wake"):
        _link.wake()


async def drop_session() -> None:
    """Текущую обычную сессию закрыть: живость линка сказала «недоступен», а TCP
    полуоткрыт — слова уходили бы в никуда до keepalive ядра. Слушатель ждёт
    новую сессию, клиент переподключается своим циклом."""
    if _link is not None and hasattr(_link, "drop_session"):
        await _link.drop_session()


__all__ = ["DEFAULT_PORT", "channel_port", "pair_hosts", "set_on_event", "set_on_notes", "online", "attach_steps",
           "ensure",
           "shutdown", "send", "flush_outbox", "send_package", "pair_accepted", "pair_wrong", "pair_close", "wake",
           "drop_session"]
