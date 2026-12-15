"""ops.py — исполнение договора gw.channel над памятью процесса, хранилищем и частями модуля."""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.gw.channel import push, retry
from awgbot.agent.gw.channel import server as server_mod
from awgbot.agent.gw.channel._ctx import Ctx
from awgbot.agent.gw.channel.inbound import link_alive
from awgbot.agent.gw.channel import relay as relay_mod
from awgbot.agent.gw.channel.model import QUEUE_PER_KIND, Broken, Delivery, Server, State, Traffic
from awgbot.agent.gw.channel.model import Relay as RelayState
from awgbot.agent.gw.channel.relay import Relay
from awgbot.agent.gw.channel.snap import to_wire
from awgbot.agent.wire.gwchan import kinds
from awgbot.agent.wire.gwchan.kinds import Body, Json, Kind
from awgbot.agent.wire.gwchan.snapshot import Snapshot
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Bytes, Fd, Version

log = logging.getLogger("awgbot.agent.gw.channel")

# слова шлюза, которые сервер разбирает в сессии сопряжения: фазы сопряжения по словарю и итог перехода ключей
# (`link_done` сервер в ней принимает молча); прочее сервер счёл бы нарушением и порвал сессию вместе с кодом
JOIN_SEND: Final[frozenset[Kind]] = frozenset(
    {k for k, w in kinds.WORDS.items() if w.side == "gateway" and "join" in w.phase and "first" not in w.phase}
    | {"link_done"})


def checked(kind: Kind, body: Body) -> dict[str, Json]:
    """Слово шлюза по словарю: вид не этой стороны — `invalid{why: side}`, поле не по форме — `invalid` с путём."""
    word = kinds.WORDS.get(kind)
    if word is None or word.side != "gateway":
        raise ApiError("invalid", {"path": "kind", "why": "side"})
    try:
        return kinds.build(kind, body)
    except kinds.WordError as e:
        raise ApiError("invalid", {"path": f"body.{e.field}" if e.field else "body", "why": e.why}) from None


class Channel:
    def __init__(self, ctx: Ctx, relay: Relay) -> None:
        self._ctx: Final = ctx
        self._relay: Final = relay
        self._told: str | None = None                     # причина последнего отказа снимка (под `snap_lock`)

    # ── чтения ───────────────────────────────────────────────────────────────
    def state(self) -> State:
        live = self._ctx.live
        with live.lock:
            sess = live.sess
            need = Version(live.need) if live.need is not None else None
            return State(online=sess is not None, since=live.since if sess is not None else None,
                         joining=bool(sess is not None and sess.joining), need=need,
                         need_here=bool(need is not None and live.need_here))

    def server(self) -> Server:
        return server_mod.of(self._ctx.store.server(), carries=link_alive(self._ctx))

    def relay(self) -> RelayState | None:
        live = self._ctx.live
        with live.lock:
            return relay_mod.state_of(live.relay)

    def traffic(self) -> Traffic:
        live = self._ctx.live
        with live.lock:
            return Traffic(rx=Bytes(live.rx), tx=Bytes(live.tx))

    # ── слова ────────────────────────────────────────────────────────────────
    def send(self, kind: Kind, body: Body) -> bool:
        built = checked(kind, body)
        sess = self._ctx.live.sess
        if sess is None:
            return False
        if sess.joining and kind not in JOIN_SEND:
            log.debug("канал линка: идёт сопряжение — «%s» не отправляю", kind)
            return False
        return sess.put(kind, built)

    def queue(self, kind: Kind, body: Body) -> None:
        built = checked(kind, body)
        self._ctx.store.queue_add(kind, built, QUEUE_PER_KIND)
        sess = self._ctx.live.sess
        if sess is not None and not sess.joining:
            sess.put_flush()

    def queue_drop(self) -> int:
        return self._ctx.store.queue_clear()

    def snapshot_put(self, snapshot: Snapshot) -> bool:
        live = self._ctx.live
        cur = to_wire(snapshot)
        # адрес второй стороны — до `snap_lock`: открытие сессии ждёт этот замок, а служба хоста может медлить
        seen = live.sess
        endpoint = push.server_endpoint(self._ctx) if seen is not None and not seen.joining else ""
        with live.snap_lock:
            # снимок не по словарю не запоминается: иначе его сборка рвала бы каждую следующую сессию; строка
            # журнала — раз на причину подряд, а не каждым тактом монитора
            bad = push.unfit(cur)
            if bad is not None:
                if bad != self._told:
                    log.warning("канал линка: снимок не собран: %s", bad)
                self._told = bad
                return False
            self._told = None
            live.snap = cur
            sess = live.sess
            if sess is None or sess.joining:
                return False
            if sess is not seen:
                # сессия сменилась между чтением и замком: адрес прочитан не для неё — редкое окно, читаем под замком
                endpoint = push.server_endpoint(self._ctx)
            return push.snapshot(self._ctx, sess, full=False, endpoint=endpoint)

    # ── повтор доставок ──────────────────────────────────────────────────────
    def retry_note(self, delivery: Delivery, broken: Broken) -> None:
        retry.note(self._ctx, delivery, broken)

    def retry_due(self, delivery: Delivery) -> bool:
        return retry.due(self._ctx, delivery)

    # ── остановка подключений ────────────────────────────────────────────────
    def hold(self, on: bool) -> None:
        live = self._ctx.live
        with live.lock:
            was, live.held = live.held, on
            sess = live.sess if on else None
        if sess is not None:
            sess.close()
        if was != on:
            log.info("канал линка: подключения %s", "остановлены" if on else "снова разрешены")
            live.kick.set()                               # цикл подключения: остановиться или подключиться сразу

    def reconnect(self) -> None:
        # зовущий только что поставил линк или перевёл его на новые ключи: клиент, погашенный долгим отсутствием
        # конфига, поднимается здесь, не дожидаясь такта `watch`; конфига всё же нет — `watch` погасит снова через
        # `LINK_GONE_S`. Остановку (`hold`) не снимает
        live = self._ctx.live
        with live.lock:
            live.retired, live.gone_since = False, None
        log.info("канал линка: переподключаюсь без паузы")
        live.redial()

    # ── резервная копия сервера ──────────────────────────────────────────────
    def backup_relay(self, file: Fd, name: str) -> RelayState:
        return self._relay.send(file, name)


__all__ = ["Channel", "JOIN_SEND", "checked"]
