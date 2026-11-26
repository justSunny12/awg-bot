"""cand_host.py — сторона хозяина гостя у кворума: состав линии второй стороны её гостевому экземпляру на этом сервере
и встречный счёт голосов гостя.

Пока этот сервер принимает пользователей второй стороны, её гостевой экземпляр здесь — лидер её линии. Линию, состав,
цифры её лидера и порт её ответчика гость знает только со слов хозяина: у него это память процесса. Слово собирается
из её `st.quo` (снимок `CandReader.core`): оно лежит в строке сессии на диске, и после перезапуска этого процесса при
лежащей основе гость сразу получает полный состав. Состав из строки автомата кандидата в слово не идёт: лидер считает
по действующему составу, а его называет только её `st.quo`. Порт и цифры — её, а не свои: о клоне голосуют её сервер
и её шлюзы, стучат они в порт её ответчика и считают её цифрами; расхождение её цифр с моими слову не мешает — этот
сервер о клоне не голосует. Признак «включён» — её слово и одна своя причина: сессия закрыта словом `need_release`
(кворум обеих линий выключен, лидер не огораживается).

Слова без линии либо с пустым составом сторона не говорит никогда: гость по такому слову снял бы ответчик. Собрать
слово не из чего — гость держит прежний состав, а сказанное ему помнится.

Слово гостю — не действие автомата: слово без связи заперло бы очередь действий `quorum_cand`. Его говорит такт; не
дошедшее повторяет следующий.

Замок один, малый и листовой — память: сказанное, поколение канала, счёт гостя, отметки. Под ним нет ни базы, ни шва:
шов пишет в локальный канал со сроком, а `hello` и `qcount` зовёт поток того же канала — слово под замком заперло бы
канал сам на себя. Слово, ушедшее в прежнюю сессию канала, сказанным новой не считается — отсюда поколение канала.

Входы:
H01 `tick`, приём не идёт (пары нет либо приём в свободном состоянии) — сказанное, счёт гостя и отметки журнала сняты,
    слова нет;
H02 `tick`, приём идёт, слово не собрать — слова нет, сказанное цело, строка журнала раз на эпизод;
H03 `tick`, слово равно сказанному — ничего;
H04 `tick`, слово новое либо сказанного нет — вызов шва; удача при прежнем поколении канала — слово сказано;
H05 `tick`, у шва нет связи — слово не сказано, память прежняя, строка журнала раз до первой удачи либо конца приёма;
H06 `hello` — новое поколение канала: сказанное и счёт гостя сняты;
H07 `qcount`, приём идёт и числа по форме — счёт в память;
H08 `qcount` иначе — счёт не тронут; числа не по форме — строка журнала;
H09 `count` — счёт либо `None`;
H10 `forget` — новое поколение канала: память пуста, отметки журнала сняты, приём до ближайшего такта не идёт.

Такт запоминает поколение канала до чтения снимка: `hello` либо удаление пары, пока снимок читался, — такт памяти
не трогает и слова не говорит (снимок мог быть о прежней паре), следующий начнёт заново.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import Final

from awgbot.agent.kernel.db import Kernel
from awgbot.agent.reserve.quorum.cand_facts import CandCore, CandReader
from awgbot.agent.reserve.quorum.cand_needs import GuestWord
from awgbot.agent.reserve.quorum.cand_win import ZONE_FREE
from awgbot.agent.wire.quorum.timing import TimingDigits

log = logging.getLogger("awgbot.agent.reserve")

# коды строк журнала — первым аргументом записи; имён узлов, цифр и порта в строках нет
LOG_SAID: Final = "qhost_said"
LOG_SAY_FAILED: Final = "qhost_say_failed"
LOG_NO_MEMBERS: Final = "qhost_no_members"
LOG_COUNT_BAD: Final = "qhost_count_bad"


@dataclass(frozen=True)
class _Word:
    """Слово гостю целиком — оно же ключ сравнения со сказанным."""
    l: str  # noqa: E741
    members: tuple[str, ...]
    timing: TimingDigits
    port: int
    active: bool


def _hosting(c: CandCore) -> bool:
    return c.paired and c.side is not None and c.inn.state not in ZONE_FREE


def _word(c: CandCore) -> _Word | None:
    """Слово по снимку; собрать не из чего (её `st.quo` нет, состав в нём пуст, линия не её) — `None`."""
    quo = c.quo
    if quo is None or not quo.members or quo.l != c.side:
        return None
    return _Word(l=quo.l, members=tuple(quo.members), timing=quo.tm, port=quo.port,
                 active=bool(quo.active) and not c.ses.line_peer)


def _whole(x: object) -> bool:
    return isinstance(x, int) and not isinstance(x, bool) and x >= 0


class CandHost:
    def __init__(self, kernel: Kernel, reader: CandReader, guest: GuestWord) -> None:
        self._kernel: Final = kernel
        self._reader: Final = reader
        self._guest: Final = guest
        self._lock: Final = threading.Lock()
        self._link = 0                           # поколение канала с гостем: растёт с его `hello` и удалением пары
        self._said: _Word | None = None          # слово, которое гость нынешнего поколения канала слышал
        self._count: tuple[int, int, int] | None = None   # счёт гостя: «да», голосующих, порог
        self._on = False                         # по последнему такту приём шёл
        self._none_told = False                  # «слово не собрать» сказано журналу — до собранного слова
        self._say_bad = False                    # «слово не ушло» сказано журналу — до удачи либо конца приёма

    # ── входы ────────────────────────────────────────────────────────────────
    def tick(self) -> None:
        """Такт `reserve.quorum`: слово гостю, когда оно не равно сказанному. Зовёт один поток."""
        with self._lock:
            link = self._link
        with self._kernel.tx() as cur:
            c = self._reader.core(cur)
        on = _hosting(c)
        word = _word(c) if on else None
        with self._lock:
            if link != self._link:               # `hello` либо удаление пары, пока читался снимок: он о прежнем
                return
            self._on = on
            if not on:
                self._said = None
                self._count = None
                self._none_told = False
                self._say_bad = False
                return
            said = self._said
            first = word is None and not self._none_told
            self._none_told = word is None
        if word is None:
            if first:
                log.warning("%s: слово гостю о кворуме собрать не из чего, гость держит прежний состав",
                            LOG_NO_MEMBERS)
            return
        if word == said:
            return
        try:
            # вне замка и вне транзакции: запись в локальный канал со сроком
            self._guest.quorum(word.l, word.members, word.timing, word.port, word.active)
        except ConnectionError as e:             # прочее — вызывающему: такт запишет сам, слово не сказано
            with self._lock:
                first, self._say_bad = not self._say_bad, True
            if first:
                log.warning("%s: слово гостю о кворуме не ушло: %s", LOG_SAY_FAILED, type(e).__name__)
            return
        with self._lock:
            kept = link == self._link            # канал поднят заново, пока слово шло, — оно могло уйти в прежнюю
            if kept:
                self._said = word
            self._say_bad = False
        if kept:
            log.info("%s: линия %s, узлов %d, включён: %s", LOG_SAID, word.l, len(word.members), word.active)

    def hello(self) -> None:
        """Гость начал новую сессию локального канала: состав у него — память процесса, сказанное прежней сессии он
        мог не слышать, а его счёт прежней сессии устарел. В канал не пишет и транзакций не открывает: зовётся
        потоком канала."""
        with self._lock:
            self._link += 1
            self._said = None
            self._count = None

    def qcount(self, y: int, v: int, t: int) -> None:
        """Счёт голосов гостя: «да» `y` из `v` голосующих, порог `t`. Берётся, только когда по последнему такту приём
        шёл. Зовётся потоком канала."""
        if not (_whole(y) and _whole(v) and _whole(t) and y <= v):
            log.warning("%s: счёт голосов гостя не по форме", LOG_COUNT_BAD)
            return
        with self._lock:
            if self._on:
                self._count = (y, v, t)

    def forget(self) -> None:
        """Пара удалена. Замка входов не требует: такт в это время может ждать замка записи базы, который держит
        вызывающий. Слово, которое в этот миг идёт гостю, сказанным не считается."""
        with self._lock:
            self._link += 1
            self._said = None
            self._count = None
            self._on = False
            self._none_told = False
            self._say_bad = False

    # ── чтения ───────────────────────────────────────────────────────────────
    def count(self) -> tuple[int, int, int] | None:
        with self._lock:
            return self._count


__all__ = ["CandHost", "LOG_COUNT_BAD", "LOG_NO_MEMBERS", "LOG_SAID", "LOG_SAY_FAILED"]
