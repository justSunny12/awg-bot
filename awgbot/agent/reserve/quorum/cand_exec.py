"""cand_exec.py — исполнение открытия у стороны кандидата: память точек ключа кворума и вход процесса открытия.

Шлюз основы присылает свою точку словом `qshare` по гостевому каналу. Правило автомата (`P39`) значения точки не
видит: в строке лежит только её номер `x`, саму точку до запуска процесса держит эта память. Набралось точек на порог
— вход процесса кладётся в память `take` (`Take.open_input`) и лишь затем автомату идёт `take:input`: событие запуска
уходит автомату приёма той же транзакцией, и к его действию вход уже должен лежать. Правило запуск не взяло либо
событие не прошло — положенный вход убирается (`Take.open_drop`), точки остаются до следующей попытки, а она идёт под
новым номером открытия.

Точка — секрет: значение, ящик кворума и вход процесса не идут ни в строку, ни в событие, ни в журнал, ни в текст
исключения; в строках журнала — слот и число точек. Какие точки идут в счёт, решает запуск — по строке, а не по номеру
сработавшего правила: номер точки лежит в строке, и точка — того ключа, что выбран сейчас. После перезапуска номера в
строке есть, а значений в памяти нет — повтор слова правило не трогает, а точка возвращается. Приём слова сверяет
только ключ: точка другого поколения принятую под тем же номером не заменяет. Память живёт, пока решение собирает
точки: запуск зовётся за каждым словом и каждым тактом и при иной стадии её очищает; от живости гостевого канала
шлюза она не зависит.

Замка здесь нет: входы зовёт сторона под своим замком входов; `forget` — простое присваивание, его зовут и без замка.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Final

from awgbot.agent.kernel.db import Kernel
from awgbot.agent.reserve.fsm.engine import Engine
from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.pair.keys.model import GATEWAY_X0, M_LEN, RESERVE_X
from awgbot.agent.reserve.quorum.cand_blind import OwnEye
from awgbot.agent.reserve.quorum.cand_facts import CandCore
from awgbot.agent.reserve.quorum.cand_model import CandData, OpenReady, PeerKeys, ShareIn
from awgbot.agent.reserve.quorum.cand_needs import PeerSecrets, PkgRead
from awgbot.agent.reserve.quorum.cand_table import KEY
from awgbot.agent.reserve.quorum.cand_take import stage
from awgbot.agent.reserve.quorum.lead_turn import rid
from awgbot.agent.reserve.take.api import Take
from awgbot.agent.reserve.take.model import SharesSecret, new_oid
from awgbot.agent.wire.quorum.words import QShare

log = logging.getLogger("awgbot.agent.reserve")

SHARE: Final = "gw:qshare"
INPUT: Final = "take:input"
LAUNCH: Final = "P40"                    # строка таблицы, которой запуск состоялся
SLOT_MAX: Final = 253                    # предел — типа `cand_model.ShareIn.slot`
# коды строк журнала — первым аргументом записи
LOG_BAD: Final = "qcand_share_bad"
LOG_STARTED: Final = "qcand_open_started"


@dataclass(frozen=True)
class _Point:
    """Точка шлюза в памяти: значение и ключ, чьей она (поколение и отпечаток многочлена)."""
    y: str
    q_gen: int
    qf: str


def formed(slot: int, word: QShare) -> bool:
    """Точка по форме: слот шлюза, номер — от слота, значение — hex ровно длины `M`. Разбор байт терпит пробелы,
    поэтому сверяются и число байт, и длина строки."""
    if not 1 <= slot <= SLOT_MAX or word.x != slot + GATEWAY_X0:
        return False
    if len(word.y) != 2 * M_LEN:
        return False
    try:
        return len(bytes.fromhex(word.y)) == M_LEN
    except ValueError:
        return False


class CandExec:
    def __init__(self, engine: Engine, kernel: Kernel, take: Take, keys: PeerSecrets, pkg: PkgRead,
                 eye: OwnEye) -> None:
        self._engine: Final = engine
        self._kernel: Final = kernel
        self._take: Final = take
        self._keys: Final = keys
        self._pkg: Final = pkg
        self._eye: Final = eye
        self._points: dict[int, _Point] = {}             # по номеру `x`: новая точка того же номера заменяет прежнюю

    def share(self, slot: int, word: QShare) -> None:
        """Слово шлюза основы `slot` с его точкой: не по форме — строка журнала, автомату оно не идёт; по форме —
        событие автомату, затем точка в память, если она ключа, выбранного сейчас. Идёт ли она в счёт, решает
        запуск."""
        if not formed(slot, word):
            log.warning("%s slot=%d", LOG_BAD, slot)
            return
        self._engine.send(KEY, Event(SHARE, ShareIn(slot=slot, x=word.x, q_gen=word.q_gen, qf=word.qf)))
        k = self._chosen()
        if k is None or (word.q_gen, word.qf) != (k.q_gen, k.qf):
            return
        self._points[word.x] = _Point(word.y, word.q_gen, word.qf)

    def launch(self, c: CandCore) -> bool:
        """Запуск открытия, если точек хватает: условия — те же, что у правила запуска, чтобы оно сработало. Истина
        — открытие пошло. Событие не прошло — исключение уходит вызывающему, вход убран."""
        d = self._data()
        side = c.side if c.paired else None
        if side is None or not stage(d, "points"):
            self._points = {}                            # точки — часть решения: следующему они не годятся
            return False
        if c.inn.state != "idle":
            return False
        k = self._chosen()
        if k is None or not k.qbox or k.thr <= 0:
            return False
        points = {x: p.y for x, p in self._points.items()
                  if x in d.points and (p.q_gen, p.qf) == (k.q_gen, k.qf)}
        # сервер, который сам видит её бот, своей долей ключ не собирает; приём в покое — сверено выше
        if k.y and self._eye.look(side, hosting=False, up_s=c.own.up_s).view == "uns":
            points[RESERVE_X] = k.y
        if len(points) < k.thr:
            return False
        secret = SharesSecret(points=tuple(sorted(points.items())), box=k.qbox, t=k.thr)
        oid = new_oid()                                  # новый на каждую попытку: убранный вход не оживает
        started = False
        try:
            self._take.open_input(oid, "share", secret)
            started = rid(self._engine.send(KEY, Event(INPUT, OpenReady(oid=oid)))) == LAUNCH
        finally:
            if not started:
                # факты сменились между счётом и переходом либо событие не прошло: вход без запуска не лежит
                self._take.open_drop(oid)
        if not started:
            return False
        self._points = {}
        log.info("%s oid=%s points=%d", LOG_STARTED, oid, len(secret.points))
        return True

    def forget(self) -> None:
        """Пары больше нет: точки — прочь."""
        self._points = {}

    # ── внутреннее ───────────────────────────────────────────────────────────
    def _chosen(self) -> PeerKeys | None:
        # исполнитель шва читает состояние соединением вызывающего потока: чтение — в своей транзакции
        with self._kernel.tx():
            return self._keys.chosen(self._pkg())

    def _data(self) -> CandData:
        d = self._engine.row(KEY).data
        assert isinstance(d, CandData)
        return d


__all__ = ["CandExec", "INPUT", "LAUNCH", "LOG_BAD", "LOG_STARTED", "SHARE", "formed"]
