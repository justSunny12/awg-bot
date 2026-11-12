"""client.py — сторона принявшего: подключение к адресу пригласившего в /30
линка пары, сессия сопряжения (hello{pair, eph} → pair_eph → код своему
админу → pair_ok → pair_admin → линк на новые ключи) и обычная сессия (hello →
st), переподключение с отступом и джиттером."""
from __future__ import annotations

import asyncio
import contextlib

from awgbot.domain.services.reserve.pairing import PairPeerOld, PairSameLine
from awgbot.util import backoff, gwlink, pairproto

from .common import _Session, caps_in, channel_key, close_session, log, send_line
from .inbound import InboundMixin

NO_ANSWER_ATTEMPTS = 3        # подключений без ответа подряд — сказать принявшему (Т-Р6б)


class PairClient(InboundMixin):
    def __init__(self, services):
        self.services = services
        self._task: asyncio.Task | None = None
        self._sess: _Session | None = None
        self._confirmed = False
        self._wake = asyncio.Event()
        self._dead = False

    @property
    def online(self) -> bool:
        return self._sess is not None and self._sess.hello

    @property
    def dead(self) -> bool:
        """Сопряжение кончилось отказом или срывом pair_admin — цикл вышел насовсем."""
        return self._dead

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(self._run())

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        if self._sess is not None:
            await close_session(self._sess)
            self._sess = None

    def wake(self) -> None:
        self._wake.set()

    async def drop_session(self) -> None:
        """Сессию закрыть по «недоступен» живости: сокет полуоткрыт, readline не
        вернётся до keepalive ядра. Цикл подключения продолжает с отступа, «снова
        на связи» его будит (wake)."""
        sess = self._sess
        if sess is not None:
            log.info("канал пары: сессия закрыта — линк пары молчит")
            await close_session(sess)                         # finally _connect_once снимет _sess и отметки

    async def _run(self) -> None:
        attempt = 0
        while not self._dead:
            try:
                await self._connect_once()
            except asyncio.CancelledError:
                raise
            except Exception as e:                        # noqa: BLE001
                log.info("канал пары: нет связи (%s)", e)
            if self._confirmed:
                attempt, self._confirmed = 0, False
            delay = backoff.backoff_delay(backoff.RECONNECT_S, attempt)
            attempt += 1
            if attempt == NO_ANSWER_ATTEMPTS:
                # принявший ждёт кода, а пригласивший не отвечает — сказать один раз (Т-Р6б)
                st = await asyncio.to_thread(self.services.reserve_invite)
                if st.get("role") == "acceptor" and st.get("state") in ("waiting", "connected"):
                    target = await asyncio.to_thread(self.services.reserve_connect_address)
                    await self.event("no_answer", st, host=(target or ("", 0))[0], port=(target or ("", 0))[1])
            self._wake.clear()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._wake.wait(), delay)
                attempt = 0

    async def _connect_once(self) -> None:
        target = await asyncio.to_thread(self.services.reserve_connect_address)
        secret = await asyncio.to_thread(self.services.reserve_channel_secret)
        if not target or not secret:
            raise OSError("адрес или ключ канала пары не определены")
        sess: _Session | None = None
        try:
            # открытие — внутри try: отмена задачи или сбой до него (сборка hello в потоке)
            # оставляли бы сокет без close
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(target[0], target[1], limit=gwlink.MAX_LINE), timeout=gwlink.CONNECT_S)
            gwlink.tcp_keepalive(writer)
            sess = _Session(writer, channel_key(secret), listener=False)
            pairing = await asyncio.to_thread(self.services.reserve_accept_hello_body)
            body = dict(pairing) if pairing else await asyncio.to_thread(self.services.reserve_hello_body)
            body["nonce"] = gwlink.nonce_b64(sess.sn)
            sess.sn_sent = True
            sess.seq += 1
            writer.write(gwlink.pack(sess.key, "hello", body, seq=sess.seq, pad=gwlink.PAD_DELTA))
            await writer.drain()
            first = await asyncio.wait_for(reader.readline(), gwlink.FIRST_LINE_S)
            if not first:
                return
            msg = gwlink.unpack(sess.key, first, nonce=sess.sn)
            sess.cn = gwlink.nonce_from(msg.get("nonce"))
            last_seq = int(msg.get("seq") or 0)
            self._confirmed = True
            if pairing:
                sess.pairing = True
                await self._pairing_loop(reader, sess, msg, last_seq)
                return
            if msg.get("t") != "st":
                return
            caps_in(sess, msg.get("caps"))                 # до «на связи»: такты шлют по возможностям этой сессии
            # и в состояние пары — тоже до «на связи»: слово такта в окне до разбора этого st собиралось бы
            # по возможностям прошлой сессии (st подписан моим нонсом — это слово второй стороны)
            await asyncio.to_thread(self.services.reserve_hello_caps_in, list(sess.caps))
            sess.hello = True
            self._sess = sess
            await self.notes(await asyncio.to_thread(self.services.reserve_session_opened, {"caps": msg.get("caps") or []}))
            await self._handle_safe(sess, msg)
            if not await send_line(sess, "st", await asyncio.to_thread(self.services.reserve_st_body_sent)):
                return
            await self.flush_outbox()
            while True:
                line = await reader.readline()
                if not line:
                    break
                msg = gwlink.unpack(sess.key, line, last_seq=last_seq, nonce=sess.sn)
                last_seq = int(msg.get("seq") or 0)
                await self.notes(await asyncio.to_thread(self.services.reserve_last_word))
                if not await self._handle_safe(sess, msg):
                    break
        finally:
            if sess is not None:
                if self._sess is sess:
                    self._sess = None
                    with contextlib.suppress(Exception):
                        await asyncio.to_thread(self.services.reserve_session_closed)
                await close_session(sess)

    async def _pairing_loop(self, reader, sess: _Session, first: dict, last_seq: int) -> None:
        msg = first
        while True:
            kind = str(msg.get("t") or "")
            if kind == "pair_eph":
                body = pairproto.check(pairproto.PAIR_PROTO, kind, msg, pairproto.INVITER)
                try:
                    res = await asyncio.to_thread(self.services.reserve_accept_eph_in, body)
                except PairPeerOld as e:
                    # пригласивший без новой формы канала пары: пары с ним не будет, пока его не обновят —
                    # попытка закрывается сразу и со словами причины (без этого исключение уводило в
                    # переподключения, и через три попытки принявший видел ложное «не отвечает»);
                    # пригласившему — слово отказа, которое прежний выпуск знает
                    with contextlib.suppress(Exception):
                        await send_line(sess, "pair_refused", {"reason": e.reason})
                    st = await asyncio.to_thread(self.services.reserve_invite)
                    with contextlib.suppress(Exception):
                        await asyncio.to_thread(self.services.reserve_accept_abort, e.reason)
                    await self.event("refused", st, why=e.reason, text=str(e))
                    self._dead = True
                    return
                await self.event("code", await asyncio.to_thread(self.services.reserve_invite), code=res["code"])
            elif kind == "pair_wrong":
                await self.event("wrong", await asyncio.to_thread(self.services.reserve_invite),
                                 left=int(msg.get("left") or 0),
                                 code=await asyncio.to_thread(self.services.reserve_pair_live_code))
            elif kind == "pair_refused":
                why = str(msg.get("reason") or "gone")
                st = await asyncio.to_thread(self.services.reserve_invite)
                with contextlib.suppress(Exception):
                    await asyncio.to_thread(self.services.reserve_invite_cancel, why)
                await self.event("refused", st, why=why)
                self._dead = True
                return
            elif kind == "pair_ok":
                try:
                    reply = await asyncio.to_thread(self.services.reserve_accept_ok_in, msg)
                except PairSameLine:
                    # пригласившему — причина: без неё его приглашение висело бы до срока без объяснения
                    # (сторона прежнего выпуска слово не знает — рвёт сессию, как на молчание)
                    with contextlib.suppress(Exception):
                        await send_line(sess, "pair_refused", {"reason": "same_line"})
                    st = await asyncio.to_thread(self.services.reserve_invite)
                    with contextlib.suppress(Exception):
                        await asyncio.to_thread(self.services.reserve_accept_abort, "same_line")
                    await self.event("refused", st, why="same_line")
                    self._dead = True
                    return
                if not await send_line(sess, "pair_admin", reply):
                    # не дошло — пары нет: линк на новые ключи без ответа второй стороне был бы
                    # половиной пары (у него — приглашение, у меня — пара)
                    st = await asyncio.to_thread(self.services.reserve_invite)
                    with contextlib.suppress(Exception):
                        await asyncio.to_thread(self.services.reserve_accept_abort, "link")
                    await self.event("refused", st, why="link")
                    self._dead = True
                    return
                await asyncio.to_thread(self.services.reserve_accept_commit)   # только теперь — линк на новые ключи
                await self.event("linked", await asyncio.to_thread(self.services.reserve_peer),
                                 msg=await asyncio.to_thread(self.services.reserve_linked_msg))
                self._confirmed = True
                return                                    # линк переходит на новые ключи — сессия заново
            else:
                log.warning("канал пары: в сопряжении пришло «%s» — разрыв", kind[:32])
                return
            line = await reader.readline()
            if not line:
                return
            msg = gwlink.unpack(sess.key, line, last_seq=last_seq, nonce=sess.sn)
            last_seq = int(msg.get("seq") or 0)

    def _out_sess(self) -> _Session | None:
        return self._sess

    async def send(self, kind: str, body: dict | None = None) -> bool:
        if await self.withheld(kind):
            return True                                    # второй стороне без id1 — не уходит, но «ушло»
        if self._sess is None or not self._sess.hello:
            return False
        return await send_line(self._sess, kind, body)
