"""inbound.py — от принятого первого слова сервера до конца сессии: линия, открытие, раздача слов, закрытие.

Слова сервера — по виду: слова самого канала (`role` — что сервер сказал о себе, `ask` — просьба о снимке целиком,
`pong` — ответ на пробу, `rst_done` — ответ на переданную копию) разбирает канал; прочие — часть, назвавшая вид
(`Part.words`), очередью обработки по порядку прихода. Любая строка, принятая конвертом, — отметка «сервер жив» для
пробы такта `watch` (ответом на пробу считается любое слово сервера, `pong` сверх отметки ничего не делает).
Незнакомый вид (и вид без части, слово стороны шлюза) — строка журнала раз на вид
за сессию; обязательное поле не по форме — слово отброшено строкой журнала, сессия цела. Строка не принята конвертом
(подпись, повтор, порча) или длиннее предела — разрыв.
"""
from __future__ import annotations

import logging
from typing import Final, Mapping

from awgbot.agent.gw.channel import parts as parts_mod
from awgbot.agent.gw.channel import push
from awgbot.agent.gw.channel import server as server_mod
from awgbot.agent.gw.channel._ctx import WATCH_JOB, Ctx
from awgbot.agent.gw.channel.model import Server
from awgbot.agent.gw.channel.relay import Relay
from awgbot.agent.gw.channel.session import LINE_LIMIT, Sess, handle
from awgbot.agent.gw.channel.transport import Conn, TooLong
from awgbot.agent.wire import envelope
from awgbot.agent.wire.gwchan import kinds
from awgbot.agent.wire.gwchan.kinds import First, Json, Message
from awgbot.proto import release as own_release

log = logging.getLogger("awgbot.agent.gw.channel")


def seq_of(raw: Mapping[str, Json]) -> int:
    """`seq` принятого тела (конверт его уже проверил тем же приведением)."""
    got = raw.get("seq")
    if isinstance(got, bool) or not isinstance(got, (int, str)):
        return 0
    try:
        return int(got or 0)
    except ValueError:
        return 0


def link_alive(ctx: Ctx) -> bool:
    """Линк жив по последнему такту обвязки; не прочитан — не жив (шлюз трафик не несёт, пока не узнано)."""
    try:
        return bool(ctx.host.link().alive)
    except Exception:                                     # noqa: BLE001
        return False


class Inbound:
    def __init__(self, ctx: Ctx, relay: Relay) -> None:
        self._ctx: Final = ctx
        self._relay: Final = relay

    # ── первое слово ─────────────────────────────────────────────────────────
    def first(self, conn: Conn, key: bytes, cn: bytes, raw: dict[str, Json], joining: bool,
              table: parts_mod.Table) -> bool:
        """Принятое первое слово сервера (подпись сошлась). `True` — сессия своей линии была открыта."""
        first = kinds.first("server", raw)
        if first is None:
            # постоянной части нет — то же, что первое слово не по форме: ни поставщика, ни отдельной ветки
            self._need_clear()
            self._damaged(str(raw.get("t") or "")[:24], "first")
            return False
        if first.kind == "join_refused":
            self._refused(raw, joining, table)
            return False
        if first.kind == "need_release" or first.line != own_release.LINE:
            self._need(first, raw)
            return False
        self._need_clear()
        try:
            sn = envelope.nonce_from(raw.get("nonce"))
            msg = kinds.parse("server", raw)
        except (envelope.EnvelopeError, kinds.WordError) as e:
            self._damaged(first.kind, e.code if isinstance(e, envelope.EnvelopeError) else (e.field or e.why))
            return False
        pairing = msg.kind == "join_eph"
        if pairing and not joining:
            log.warning("канал линка: сервер ответил сопряжением на обычное приветствие — разрыв")
            return False
        sess = Sess(conn=conn, key=key, cn=cn, sn=sn, last_in=seq_of(raw), joining=pairing, now=self._ctx.now,
                    account=lambda rx, tx: self._ctx.live.account(rx=rx, tx=tx),
                    flush=lambda s: push.flush(self._ctx, s))
        self._session(sess, msg, table)
        return True

    @staticmethod
    def _damaged(kind: str, why: str) -> None:
        log.warning("канал линка: первое слово сервера «%s» не по форме (%s)", kind, why)

    def _refused(self, raw: dict[str, Json], joining: bool, table: parts_mod.Table) -> None:
        log.info("канал линка: сервер отказал в сопряжении")
        handler = table.handlers.get("join_refused")
        if not joining or handler is None:
            return
        try:
            msg = kinds.parse("server", raw)
        except kinds.WordError as e:
            log.warning("канал линка: отказ сопряжения не по форме (%s)", e.field or e.why)
            return
        handle(msg.kind, handler, msg.body)

    def _need(self, first: First, raw: dict[str, Json]) -> None:
        live = self._ctx.live
        field = raw.get("need") if first.kind == "need_release" else first.version
        need, here = server_mod.need_of(first, field if isinstance(field, str) else first.version)
        with live.lock:
            live.need, live.need_here = need, here
            told = live.need_told
            live.need_told = f"{need}:{here}:{first.version}:{first.line}"
        if told != live.need_told:
            log.info("канал линка: сервер на другой линии выпусков (выпуск %s, линия %s) — %s", first.version,
                     first.line, f"шлюзу нужен выпуск {need}" if here else f"серверу нужна линия {need}")

    def _need_clear(self) -> None:
        live = self._ctx.live
        with live.lock:
            live.need, live.need_here, live.need_told = None, False, ""

    # ── сессия ───────────────────────────────────────────────────────────────
    def _session(self, sess: Sess, msg: Message, table: parts_mod.Table) -> None:
        ctx = self._ctx
        live = ctx.live
        server = None
        if msg.kind == "role":
            server = self._role(msg.body, opened=True)
        # адрес — до замков и при любом снимке: снимок может лечь, пока сессия ждёт `snap_lock`
        endpoint = "" if sess.joining else push.server_endpoint(ctx)
        # `snap_lock` — снаружи `live.lock` (во всём канале только так): снимок, положенный, пока сессию открывают
        # (такт `gw.mon`, который будит сам коммит `role`), ждёт, пока её первые слова не встанут в очередь
        with live.snap_lock, live.lock:
            # подключения остановили (`hold`) или клиента погасили, пока шла попытка: сессия не начинается — иначе
            # остановка, пришедшая между проверкой попытки и записью сессии, не закрыла бы её
            held = live.idle() or live.stopping
            if not held:
                live.snap_sent, live.rev = None, 0
                if not sess.joining:
                    # слова, которые обязаны дойти, и снимок целиком — в очередь раньше, чем сессию видно: иначе
                    # чужой снимок в этом окне ушёл бы раньше них, а за ним — второй снимок целиком (поток отправки
                    # ещё не запущен — слова только встают в очередь)
                    sess.put_flush()                      # ответ на документ — раньше снимка с прежними отпечатками
                    push.guarded(ctx, sess, full=True, endpoint=endpoint)    # не собран — сессия живёт, следующий уйдёт целиком
                live.sess, live.since = sess, ctx.clock.moment()
                # счёт тишины для пробы — с открытия, порог тянется заново: проба прежней сессии сюда не переходит
                live.heard, live.quiet, live.pinged = ctx.monotonic(), None, None
        if held:
            log.info("канал линка: подключения остановлены — сессия не начата")
            sess.close()
            return
        sess.start()
        log.info("канал линка: на связи с сервером%s", " (сопряжение)" if sess.joining else "")
        if not sess.joining:
            # первый шаг пробы — сразу, а не с ближайшим коммитом `gw.host`: такт монитора бывает раз в сутки
            ctx.timer.wake(WATCH_JOB)
        server_closed = False
        try:
            if sess.joining:
                handler = table.handlers.get(msg.kind)
                if handler is not None:
                    handle(msg.kind, handler, msg.body)
            elif server is not None:
                for part in table.parts:
                    try:
                        part.opened(server)
                    except Exception as e:                # noqa: BLE001 — часть не роняет сессию
                        log.warning("канал линка: часть %s на открытии сессии: %s", part.name(), e)
            server_closed = self._loop(sess, table)
        finally:
            self._end(sess, table, server_closed=server_closed)

    def _role(self, body: Mapping[str, Json], *, opened: bool = False) -> Server:
        """Что сервер сказал о себе — в базу (живёт между сессиями); ответ — то же типом договора. `opened` — первое
        слово обычной сессии: запись будет всегда (коммит модуля будит такт снимка `gw.mon`)."""
        ctx = self._ctx
        facts = server_mod.facts(body)
        ctx.store.server_put(facts, turn=opened)
        return server_mod.of(facts, carries=link_alive(ctx))

    def _loop(self, sess: Sess, table: parts_mod.Table) -> bool:
        """Чтение слов до конца сессии. `True` — соединение закрыл сервер (конец потока); обрыв по решению шлюза
        (строка сверх предела, слово не принято конвертом), остановка и закрытая сессия — `False`."""
        ctx = self._ctx
        while sess.alive and not ctx.live.stopping:
            try:
                line = sess.conn.readline(LINE_LIMIT, None)
            except TooLong:
                log.warning("канал линка: строка с сервера сверх предела — разрыв")
                return False
            if line is None:
                continue
            if not line:
                return True
            ctx.live.account(rx=len(line))
            try:
                raw = envelope.unpack(sess.key, line, last_seq=sess.last_in, nonce=sess.cn)
            except envelope.EnvelopeError as e:
                log.warning("канал линка: слово с сервера отвергнуто — %s", e.code)
                return False
            sess.last_in = seq_of(raw)
            ctx.live.heard = ctx.monotonic()              # только после конверта: чужая строка жизнь не доказывает
            self._take(sess, table, raw)
        return False

    def _take(self, sess: Sess, table: parts_mod.Table, raw: dict[str, Json]) -> None:
        try:
            msg = kinds.parse("server", raw)
        except kinds.WordError as e:
            if e.why in ("unknown_kind", "side"):
                self._unknown(sess, raw.get("t"))
            else:
                log.info("канал линка: слово «%s» отброшено: поле %s (%s)", str(raw.get("t"))[:32], e.field, e.why)
            return
        kind = msg.kind
        if kind == "role":
            if not sess.joining:
                self._role(msg.body)
            return
        if kind == "pong":
            return                                        # отметку «сервер жив» уже поставил цикл чтения
        if kind == "ask":
            if msg.body.get("what") == "snap":
                self._ctx.store.turn()                    # коммит будит такт снимка `gw.mon`: он положит свежий
                endpoint = "" if sess.joining else push.server_endpoint(self._ctx)    # служба хоста — не под `snap_lock`
                with self._ctx.live.snap_lock:
                    push.guarded(self._ctx, sess, full=True, endpoint=endpoint)
            return
        if kind == "rst_done":
            self._relay.answered(msg.body)
            return
        handler = table.handlers.get(kind)
        if handler is None:
            self._unknown(sess, kind)
            return
        sess.inbox.put(kind, handler, msg.body)

    def _unknown(self, sess: Sess, kind: object) -> None:
        name = str(kind)[:32]
        if name in sess.unknown:
            return
        sess.unknown.add(name)
        log.info("канал линка: с сервера пришло незнакомое «%s» — пропускаю", name)

    def _end(self, sess: Sess, table: parts_mod.Table, *, server_closed: bool) -> None:
        live = self._ctx.live
        if live.stopping:
            sess.inbox.abandon()
            sess.abandon()
        else:
            if server_closed:
                # сервер закрыл соединение: пока дообрабатывается прочитанное, слово «обязано дойти» не пишется в
                # мёртвый сокет (запись после FIN сдаётся и снимала бы его из очереди) — ждёт следующей сессии.
                # Обрыв по решению шлюза — сокет ещё жив: ответы на принятые слова уходят в нём, закрытие — после
                sess.close()
            sess.inbox.drain()
            sess.finish()
        with live.lock:
            if live.sess is sess:
                live.sess, live.since, live.snap_sent = None, None, None
        sess.close()
        self._relay.cut()
        for part in table.parts:
            try:
                part.closed()
            except Exception as e:                        # noqa: BLE001 — закрытие у прочих всё равно идёт
                log.warning("канал линка: часть %s на закрытии сессии: %s", part.name(), e)
        log.info("канал линка: сессия с сервером закрыта")


__all__ = ["Inbound", "link_alive", "seq_of"]
