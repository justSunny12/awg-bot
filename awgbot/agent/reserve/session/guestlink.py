"""guestlink.py — гостевой канал шлюзов основы на этом сервере (долгая задача `reserve.guest_link`).

Шлюз второго сервера подключается внутри своего постоянного линка к стороне зоны своего слота: слушатель — на адресе
зоны в /30 стороны (первый адрес) и порту гостевого канала стороны, сокет открывает служба хоста в пространстве зоны
(`SessionHost.guest_socket`), сам процесс в зону не входит. Подпись — ключом из PSK стороны (`wire/keys.guest_key`;
секрет — не в журнал). Одна сессия на слот: новая вытесняет старую.

Первое слово шлюза — `hello{slot, version, line}` (без нонса — только оно); из него сначала берутся выпуск и линия:
линия другая — `need_release` и закрытие (шлюз не входит); своя — разбор целиком, слот должен совпасть со стороной.
Первые слова резерва — `state` (что с приёмом пользователей его сервера) и `addr` (подсказка адреса его сервера, если
свежая); дальше — слова кворума линии основы (`qview`, `qshare`, `qtake_ok`, `qtake_no` — кворуму,
`quorum.guest_word_in`) и повтор `state` по смене. Незнакомый вид — строкой журнала раз на вид за сессию (не больше `GW_UNKNOWN_KINDS`), сессия цела: это слово
выпуска новее той же линии; порча известного вида — разрыв.

Живость шлюза основы — машина `wire/live` над счётчиком приёма стороны зоны (`zone.link_rx`) с пробой `ping`; «не
отвечает» сессию не закрывает. Такт — из такта `reserve.liveness` (`tick`), подсказка адреса — из `reserve.endpoint`.
"""
from __future__ import annotations

import ipaddress
import threading
from dataclasses import dataclass, field
from typing import Final

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.reserve.fsm.views import CandView, InView
from awgbot.agent.reserve.session._ctx import Ctx, log
from awgbot.agent.reserve.session.api import Conn, Listener
from awgbot.agent.reserve.session.frame import Broken, Frame
from awgbot.agent.reserve.session.gwaddr import Hints
from awgbot.agent.reserve.session.inbound import need_of
from awgbot.agent.reserve.session.model import GW_UNKNOWN_KINDS, GwPeer
from awgbot.agent.wire import envelope, keys
from awgbot.agent.wire.live import liveness as live
from awgbot.agent.wire.pair import guest as gw
from awgbot.agent.wire.pair import words
from awgbot.agent.wire.pair.words import NeedRelease, WireError
from awgbot.agent.wire.quorum.words import QShare, QTakeNo, QTakeOk, QView
from awgbot.proto.release import LINE
from awgbot.proto.types import Addr4, Port

# приём не открыт: шлюзу основы — `state{idle}`, при живом решении кандидата — `state{taking}`
CLOSED: Final = frozenset({"idle", "relaying"})
LOOP_S: Final = 5.0                      # сверка слушателей со сторонами зоны
POLL_S: Final = 1.0
GwStateKey = tuple[str, int, str | None, int | None, str | None]


@dataclass
class _Sess:
    frame: Frame
    slot: int
    peer: GwPeer
    unknown: set[str] = field(default_factory=set)
    lv: live.Liveness = field(default_factory=live.Liveness)


class Guest:
    def __init__(self, c: Ctx) -> None:
        self._c = c
        self._lock = threading.Lock()
        self._sess: dict[int, _Sess] = {}
        self._lst: dict[int, tuple[tuple[Addr4, Port], Listener]] = {}
        self._said: GwStateKey | None = None
        self.hints = Hints(c.mono, c.jitter)

    # ── что видят соседи ─────────────────────────────────────────────────────
    def say(self, slot: int, word: gw.GwWord) -> bool:
        with self._lock:
            sess = self._sess.get(int(slot))
        return sess is not None and sess.frame.send(*gw.encode(word))

    def alive(self, slot: int) -> bool:
        with self._lock:
            sess = self._sess.get(int(slot))
        return sess is not None and not sess.frame.closed and sess.lv.state != "down"

    def peers(self) -> tuple[GwPeer, ...]:
        with self._lock:
            return tuple(s.peer for _slot, s in sorted(self._sess.items()))

    def state_changed(self) -> None:
        with self._lock:
            self._said = None

    # ── такты ────────────────────────────────────────────────────────────────
    def tick(self) -> None:
        """Живость шлюзов основы на связи и `state` по смене."""
        with self._lock:
            sessions = list(self._sess.values())
        for sess in sessions:
            try:
                rx = self._c.zone.link_rx(sess.slot)
            except Exception:                             # noqa: BLE001 — не узнать ≠ тишина
                rx = None
            step = live.step(sess.lv, self._c.mono(), rx, suspect_s=self._c.suspect_s(), probe_s=self._c.probe_s())
            if step == "ping":
                sess.frame.send(*gw.encode(gw.GwPing(n=sess.lv.nonce)))
            elif step == "down":
                log.warning("гостевой канал: шлюз %s второго сервера не отвечает по линку", sess.slot)
        word = self._state()
        if word is None:
            return
        key = (word.state, word.move, word.reason, word.e, word.why)
        with self._lock:
            if key == self._said:
                return
            self._said = key
        for sess in sessions:
            sess.frame.send(*gw.encode(word))

    def addr_tick(self, endpoint: str, handshake: int | None, now: float) -> None:
        """Подсказка адреса второго сервера её шлюзам: по смене и повтором, пока свежий."""
        got = self.hints.tick(endpoint, handshake, now)
        if got is None:
            return
        with self._lock:
            sessions = list(self._sess.values())
        if sessions:
            log.info("гостевой канал: адрес второго сервера по линку пары — %s: подсказка её шлюзам", got)
        for sess in sessions:
            sess.frame.send(*gw.encode(gw.GwAddr(ip=got)))

    def _state(self) -> gw.GwState | None:
        """`state{state, move, reason, e, why}` по проекции приёма (`InView`): приём открыт (всё от открытия до
        возврата: `opening` … `serving`, `releasing`) — `serving`, иначе (`idle`, `relaying`) — `idle`; номер
        переезда — тот, что принимается (`InView.move`), вид и код срыва — оттуда же; эпоха линии — эпоха приёма и по
        `st` второй стороны. Приём не открыт, а у кандидата её линии живо решение «забираю» (`CandView.taking`) —
        `taking`: по `idle` шлюз откатил бы эпоху, поднятую `qtake`. Проекция приёма либо кандидата не прочиталась —
        `None`: в этот такт `state` не говорится (не «приёма нет» и не «решения нет»)."""
        c = self._c
        try:
            iv = c.engine.view(InView)
        except Exception as e:                            # noqa: BLE001 — не узнать ≠ приёма нет: следующий такт
            log.info("гостевой канал: состояние приёма не прочиталось: %s", e)
            return None
        state: gw.InState = "idle" if iv.state in CLOSED else "serving"
        if state == "idle":
            try:
                if c.engine.view(CandView).taking is not None:
                    state = "taking"
            except Exception as e:                        # noqa: BLE001 — не узнать ≠ решения нет: следующий такт
                log.info("гостевой канал: решение кандидата не прочиталось: %s", e)
                return None
        line_e = 0
        try:
            peer_st = c.own_data().peer_st
            if peer_st is not None and peer_st.jrn is not None:
                line_e = int(peer_st.jrn.mine.e)
        except Exception:                                 # noqa: BLE001 — строка не прочиталась: без эпохи линии
            pass
        known = max(int(iv.epoch), line_e)
        return gw.GwState(state=state, move=int(iv.move), reason=iv.kind, e=known or None, why=iv.why)

    # ── долгая задача ────────────────────────────────────────────────────────
    def run(self, stop: threading.Event) -> None:
        try:
            while not stop.is_set():
                self._reconcile(stop)
                stop.wait(LOOP_S)
        finally:
            self._close(set(self._lst))

    def _reconcile(self, stop: threading.Event) -> None:
        c = self._c
        try:
            sides = c.zone.sides() if c.store.paired() else ()
        except Exception as e:                            # noqa: BLE001 — не узнать: слушатели прежние
            log.info("гостевой канал: стороны зоны не прочитались: %s", e)
            return
        want: dict[int, tuple[Addr4, Port]] = {}
        for side in sides:
            try:
                hosts = list(ipaddress.ip_network(side.cidr, strict=False).hosts())
                want[int(side.slot)] = (Addr4(str(hosts[0])), Port(int(side.chan)))
            except (ValueError, IndexError):
                continue
        with self._lock:
            stale = {s for s, (where, _l) in self._lst.items() if want.get(s) != where}
        self._close(stale)
        if not want:
            self.hints.reset()
        for slot, where in want.items():
            with self._lock:
                if slot in self._lst:
                    continue
            try:
                lst = c.net.adopt(c.host.guest_socket(*where))
            except (HostRefused, OSError) as e:
                log.info("гостевой канал: слушатель слота %s не поднят: %s", slot, e)
                continue
            with self._lock:
                self._lst[slot] = (where, lst)
            threading.Thread(target=self._accept, args=(slot, lst, stop), name="reserve.guest_listen",
                             daemon=True).start()

    def _close(self, slots: set[int]) -> None:
        for slot in slots:
            with self._lock:
                got = self._lst.pop(slot, None)
                sess = self._sess.get(slot)
            if got is not None:
                try:
                    got[1].close()
                except OSError:
                    pass
            if sess is not None:
                sess.frame.close()

    def _accept(self, slot: int, lst: Listener, stop: threading.Event) -> None:
        while not stop.is_set():
            with self._lock:
                if self._lst.get(slot, (None, None))[1] is not lst:
                    return
            try:
                conn = lst.accept(POLL_S)
            except TimeoutError:
                continue
            except OSError:
                return
            if conn is not None:
                threading.Thread(target=self._serve, args=(slot, conn, stop), name="reserve.guest_session",
                                 daemon=True).start()

    def _serve(self, slot: int, conn: Conn, stop: threading.Event) -> None:
        try:
            psk = self._c.zone.side_psk(slot)
            key = keys.guest_key(psk) if psk else b""
        except Exception:                                 # noqa: BLE001 — ключа нет: сессии нет (секрет не в журнал)
            key = b""
        if not key:
            log.info("гостевой канал: стороны зоны слота %s нет — соединение закрыто", slot)
            _quiet(conn)
            return
        frame = Frame(conn, key, self._c.wall, starter=False)
        sess: _Sess | None = None
        try:
            first = frame.recv(envelope.FIRST_LINE_S)
            if first is None or str(first.get("t") or "") != "hello":
                return
            seen = words.peek_line("hello", first)
            if seen is None:
                return
            version, line = seen
            if line != LINE:
                frame.send(*gw.encode(NeedRelease(need=need_of(self._c, line), line=LINE)))
                log.warning("гостевой канал: шлюз %s на другой линии выпусков (%s) — не входит", slot, line)
                return
            hello = gw.decode("hello", first, "gateway")
            if not isinstance(hello, gw.GwHello) or int(hello.slot) != slot:
                log.warning("гостевой канал: слот в hello не тот, что у стороны зоны %s — сессия разорвана", slot)
                return
            sess = _Sess(frame=frame, slot=slot, peer=GwPeer(slot=slot, version=version, line=line,
                                                              since=self._c.clock.moment()))
            live.word(sess.lv, self._c.mono())
            with self._lock:
                old, self._sess[slot] = self._sess.get(slot), sess
            if old is not None:
                old.frame.close()
            log.info("гостевой канал: шлюз %s второго сервера на связи", slot)
            state = self._state()
            if state is not None:
                frame.send(*gw.encode(state))
            else:
                # слово не узнано — ближайший такт, узнав, скажет его всем сессиям, и этой
                self.state_changed()
            addr = self.hints.addr()
            if addr is not None:
                frame.send(*gw.encode(gw.GwAddr(ip=addr)))
            self._loop(sess, stop)
        except TimeoutError:
            log.info("гостевой канал: шлюз %s не прислал hello вовремя", slot)
        except (Broken, WireError) as e:
            log.warning("гостевой канал: слово шлюза %s не по форме (%s) — сессия разорвана", slot,
                        getattr(e, "why", getattr(e, "code", "")))
        finally:
            frame.close()
            if sess is not None:
                with self._lock:
                    if self._sess.get(slot) is sess:
                        self._sess.pop(slot, None)

    def _loop(self, sess: _Sess, stop: threading.Event) -> None:
        while not stop.is_set() and not sess.frame.closed:
            try:
                msg = sess.frame.recv(POLL_S)
            except TimeoutError:
                continue
            if msg is None:
                return
            live.word(sess.lv, self._c.mono())
            kind = str(msg.get("t") or "")[:32]
            try:
                word = gw.decode(kind, msg, "gateway")
            except WireError as e:
                if e.code != "unknown":
                    raise
                if kind not in sess.unknown and len(sess.unknown) < GW_UNKNOWN_KINDS:
                    sess.unknown.add(kind)
                    log.info("гостевой канал: шлюз %s прислал незнакомое «%s» — пропускаю", sess.slot, kind)
                continue
            if isinstance(word, gw.GwPing):
                sess.frame.send(*gw.encode(gw.GwPong(n=word.n)))
            elif isinstance(word, gw.GwPong):
                live.pong(sess.lv, self._c.mono(), word.n)
            elif isinstance(word, (QView, QShare, QTakeOk, QTakeNo)):
                try:
                    self._c.quorum.guest_word_in(sess.slot, word)
                except Exception as e:                    # noqa: BLE001 — отказ приёмника сессию не рвёт
                    log.warning("гостевой канал: слово «%s» шлюза %s не принято: %s", kind, sess.slot, e)
            else:
                log.info("гостевой канал: «%s» от шлюза %s вне сессии — пропускаю", kind, sess.slot)


def _quiet(conn: Conn) -> None:
    try:
        conn.close()
    except OSError:
        pass


__all__ = ["CLOSED", "Guest", "LOOP_S", "POLL_S"]
