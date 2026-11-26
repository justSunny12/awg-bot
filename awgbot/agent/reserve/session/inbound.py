"""inbound.py — разбор слов открытой сессии канала пары, маршруты приёмникам, подтверждение эпизодных слов,
исполнитель действия `PairSay` движка и закрытие сессии словом `need_release`.

- Каждое слово — признак жизни второй стороны; `ping` — ответ `pong`; `pong` — машине живости; `ack` закрывает
  эпизодное действие движка (`Engine.done(ключ, effect:pair_said)`); `need_release` — событие и закрытие.
- `st` — сначала событие `word:st` своему автомату, затем приёмнику `routes["st"]` и сверка «где меня видят».
- Прочее — ровно одному приёмнику `routes[вид]` с номером сессии; отказ приёмника — строка журнала, сессия цела, `ack`
  не уходит; эпизодное слово (`words.EPISODE`) подтверждается `ack{ep, n}` после возврата приёмника — и слово чужого
  эпизода, которое приёмник проигнорировал: он его принял, повторять его второй стороне незачем.
- Приёмник сессии сопряжения отверг конверт `pair_ok` / `pair_admin` (`pair.api.WordRefused`: не по форме или не
  открылся ключом сопряжения) — `Broken("wire")`: сессия сопряжения рвётся тем же ходом, что и на слове не по форме;
  приглашение живо, обычной сессии это не касается (в ней такой отказ — как любой отказ приёмника).
- Незнакомый вид, слово не с той стороны, не по форме — `Broken("wire")`: стороны одной линии знают одни слова.

Эпизодное слово исполнитель шлёт по каждому вызову движка и исхода не даёт: повтор — расписанием движка, исход —
только подтверждением второй стороны. Ключ действия по `(ep, n)` — память процесса: после перезапуска подтверждение
прежней отправки не находит ключа, движок повторяет слово, и следующее подтверждение его закрывает.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Callable, Final, Literal, Mapping

from awgbot.agent.reserve.fsm.engine import Outcome
from awgbot.agent.reserve.fsm.table import Event, PairSay
from awgbot.agent.reserve.pair.api import WordRefused
from awgbot.agent.reserve.session._ctx import Ctx, log
from awgbot.agent.reserve.session.frame import Broken, Frame
from awgbot.agent.reserve.session.model import LineApart
from awgbot.agent.wire.pair import words
from awgbot.agent.wire.pair.st import St
from awgbot.agent.wire.pair.words import Ack, NeedRelease, Ping, Pong, Word, WireError
from awgbot.proto.release import LINE

EV_SAID: Final = "effect:pair_said"
EV_LOST: Final = "effect:pair_lost"
ACKS_MAX: Final = 256                    # ждущих подтверждения эпизодных слов в памяти
PAIRING_KINDS: Final = frozenset({"pair_hello", "pair_eph", "pair_wrong", "pair_refused", "pair_ok", "pair_admin"})
SELF_KINDS: Final = frozenset({"hello", "need_release", "ack", "ping", "pong"})   # их сеанс ведёт сам


@dataclass
class Sess:
    """Одна сессия канала пары: конверт, сопряжение ли, номер сессии (с ним слова уходят приёмникам), выпуск и линия
    второй стороны из первого слова, открыта ли (у слушателя — после первого подписанного его нонсом слова), почему
    кончилась."""
    frame: Frame
    pairing: bool
    side: words.Side                     # кто вправе слать слова этой сессии с той стороны
    sid: str = ""
    version: str = ""
    line: str = ""
    opened: bool = False
    apart: bool = False
    why: Literal["socket", "down", "wire"] = "socket"


def need_of(c: Ctx, line: str) -> str:
    """Старшая из двух линий (форма `need_release.need`)."""
    got = c.compat.release(line)
    if got is not None:
        return str(got[0])
    return max((line, LINE), key=_ver)


def _ver(v: str) -> tuple[int, ...]:
    try:
        return tuple(int(x) for x in v.split("."))
    except ValueError:
        return ()


class Inbound:
    def __init__(self, c: Ctx, *, word: Callable[[], None], pong: Callable[[str], None],
                 st_seen: Callable[[St], None]) -> None:
        self._c = c
        self._word = word
        self._pong = pong
        self._st_seen = st_seen
        self._acks: dict[tuple[str, int], tuple[str, str]] = {}
        self._lock = threading.Lock()

    # ── входящее ─────────────────────────────────────────────────────────────
    def seen(self) -> None:
        """Признак жизни второй стороны вне разбора (открытие сессии)."""
        self._word()

    def dispatch(self, sess: Sess, msg: Mapping[str, object]) -> bool:
        """Одно слово открытой сессии; `False` — сессию закрыть (`need_release`). Порча — `Broken("wire")`."""
        self._word()
        kind = str(msg.get("t") or "")[:32]
        try:
            word = words.decode(kind, msg, sess.side)
        except WireError as e:
            log.warning("канал пары: слово «%s» не по форме (%s %s) — сессия разорвана", kind[:16], e.code, e.field)
            raise Broken("wire") from None
        if isinstance(word, Ping):
            sess.frame.send(*words.encode(Pong(n=word.n)))
            return True
        if isinstance(word, Pong):
            self._pong(word.n)
            return True
        if isinstance(word, Ack):
            self._acked(word)
            return True
        if isinstance(word, NeedRelease):
            self.apart(sess, version="", line=word.line, need=word.need, mine=False)
            return False
        if kind == "hello" or (kind in PAIRING_KINDS) != sess.pairing:
            log.warning("канал пары: «%s» не в своей сессии — сессия разорвана", kind)
            raise Broken("wire")
        if isinstance(word, St):
            self._own("word:st", word)
            try:
                self._st_seen(word)
            except Exception as e:                        # noqa: BLE001 — сверка адреса сессию не рвёт
                log.warning("канал пары: сверка «где меня видят» не прошла: %s", e)
        self.route(sess, kind, word)
        return True

    def route(self, sess: Sess, kind: str, word: Word) -> None:
        """Слово приёмнику ровно один раз; эпизодное — `ack` после возврата приёмника. Отказ сопряжения открыть
        конверт (`WordRefused`) в сессии сопряжения — `Broken("wire")`, как слово не по форме."""
        fn = self._c.routes.get(kind)
        if fn is not None:
            try:
                fn(word, sess.sid)
            except WordRefused as e:
                if sess.pairing:
                    # конверт под ключом сопряжения не открылся: вторая сторона не та, за кого себя выдаёт, либо
                    # ключи разошлись — говорить с ней дальше в этой сессии нечего; исключение в журнал не идёт
                    log.warning("канал пары: конверт слова «%s» отвергнут сопряжением — сессия разорвана", kind)
                    raise Broken("wire") from None
                log.warning("канал пары: слово «%s» не принято приёмником: %s", kind, type(e).__name__)
                return
            except Exception as e:                        # noqa: BLE001 — отказ приёмника сессию не рвёт
                log.warning("канал пары: слово «%s» не принято приёмником: %s", kind, e)
                return
        if kind in words.EPISODE:
            ep, n = getattr(word, "ep"), getattr(word, "n")
            sess.frame.send(*words.encode(Ack(ep=str(ep), n=int(n))))

    def apart(self, sess: Sess, *, version: str, line: str, need: str, mine: bool, name: str = "") -> None:
        """Сессия закрывается словом `need_release` — своим (ответ на первое слово другой линии) или второй
        стороны; событие автомату `session` (у сопряжения — и `pair`, переходом). Пара не рвётся."""
        if mine:
            sess.frame.send(*words.encode(NeedRelease(need=need, line=LINE)))
        sess.apart = True
        log.warning("канал пары: у второго сервера другая линия выпусков (%s, нужен выпуск %s) — сессия закрыта",
                    line, need)
        self._own("word:need_release", LineApart(version=version, line=line, need=need, mine=mine, name=name))
        sess.frame.close()

    def _own(self, kind: str, body: object) -> None:
        try:
            self._c.engine.send("session", Event(kind, body))
        except Exception as e:                            # noqa: BLE001 — переход не лёг: сессия идёт дальше
            log.warning("канал пары: переход «%s» не записан: %s", kind, e)

    # ── эпизодные слова и `PairSay` ──────────────────────────────────────────
    def _acked(self, ack: Ack) -> None:
        with self._lock:
            got = self._acks.pop((ack.ep, int(ack.n)), None)
        if got is None:
            return                                        # прежняя отправка или чужое: движок повторит своё
        key, kind = got
        try:
            self._c.engine.done(key, Event(EV_SAID, kind))
        except Exception as e:                            # noqa: BLE001 — не закрылось: повтор движка закроет
            log.warning("канал пары: подтверждение «%s» не записано: %s", kind, e)

    def execute(self, effect: object, key: str, send: Callable[[Word], bool]) -> Outcome | None:
        """Исполнитель `PairSay`: эпизодное — одна отправка на вызов, исхода нет (закроет `ack`); прочее — одна
        отправка, исход сразу, когда слово ушло в сессию; не ушло — исхода нет (движок повторит), а у слова одной
        попытки (`once`) — исход «не ушло»: действие закрыто."""
        assert isinstance(effect, PairSay)
        word = effect.word
        kind = str(getattr(word, "KIND"))
        if kind in words.EPISODE:
            with self._lock:
                if len(self._acks) >= ACKS_MAX:
                    self._acks.pop(next(iter(self._acks)))
                self._acks[(str(getattr(word, "ep")), int(getattr(word, "n")))] = (key, kind)
            send(word)
            return None
        if send(word):
            return Event(EV_SAID, kind)
        return Event(EV_LOST, kind) if effect.once else None

    def forget(self) -> None:
        """Пары больше нет: ждущие подтверждения — прочь."""
        with self._lock:
            self._acks.clear()


__all__ = ["ACKS_MAX", "EV_LOST", "EV_SAID", "Inbound", "PAIRING_KINDS", "SELF_KINDS", "Sess", "need_of"]
