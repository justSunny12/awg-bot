"""api.py — внутренний договор локального канала бот резерва ↔ гостевой экземпляр: две стороны типами.

Канал — класс клиента `guest` у слушателя агента хоста (подпись не нужна: локальный сокет, права файла); перечень
операций гостю закрыт этими двумя протоколами — у сборки гостя модулей, чьи действия ему запрещены, просто нет.
Не договор диспетчера: операций `Api` у канала нет.

Слова канала односторонние: метод стороны ничего не отвечает (отказов кодом у канала нет); «нет связи» — канал
закрыт любой стороной или запись не прошла за срок — `ConnectionError` у зовущего (срок записи транспорта к нему же
и сводится), слово при этом второй стороной не исполнено. Слово доходит один раз и в порядке отправки; направления
друг от друга не зависят. Слово не по форме (мусор, обрывок, незнакомая операция, операция другой стороны, слова
журнала не своей стороны — `jack`, `jstale`, `jcack` от гостя) не исполняется: строка журнала без содержимого слова,
сессия цела; у стороны ищутся только имена её протокола. Сбой исполнителя стороны и строка длиннее
`model.LINE_MAX` — строка журнала и сессия закрыта на любом из двух концов (гость переподключится и скажет `hello`
заново) — как в прежнем выпуске.
Кто вправе говорить, канал не проверяет: это права файла сокета (служба хоста и сторона хоста гостя).

Сборка (`build.py` подпакета), чистая над швом транспорта:
- `host_end(conn: Conn, side: HostSide) -> End[GuestSide]` — конец канала у бота резерва: исполняет `HostSide`,
  говорит гостю через `End.peer`; `guest_end(conn: Conn, side: GuestSide) -> End[HostSide]` — конец у гостя;
- `End.peer` — прокси второй стороны (её протокол: каждый вызов — одно слово); `End.pump()` — исполнить всё, что уже
  пришло, и вернуться (без потоков); `End.run(stop)` — то же долгой задачей до остановки или закрытия канала;
- `Conn` — шов транспорта (тот же вид, что у канала пары: `session.api.Conn`): строка байтов — одно слово; потолок
  строки — `model.LINE_MAX` (не предел канала пары: реплика гостя — одно слово в десятки мегабайт): строку длиннее
  транспорт не отдаёт (`ValueError`), а конец, получив такую, не разбирает — сессия закрывается;
- `say_executor(end: End[GuestSide]) -> (GuestSay, key) -> Event | None` — исполнитель действия `GuestSay`
  движка: зовёт операцию `op` прокси гостя `end.peer` с `args`; исход — `effect:guest_<op>` (тело — у `tg`
  `right.model.GuestTold`, у прочих `None`); нет связи — исхода нет (действие ждёт повтора).
Значения едут тем же кодеком, что данные автоматов (`fsm/codec`): типы договора на той стороне — те же типы.
"""
from __future__ import annotations

from typing import Protocol, Sequence

from awgbot.agent.reserve.guest.ctl.model import GuestJrn, HostedState, WebhookState
from awgbot.agent.wire.pair.words import Word
from awgbot.agent.wire.quorum.timing import TimingDigits
from awgbot.proto.types import Addr4, Moment, SysText


class HostSide(Protocol):
    """Что гостевой экземпляр говорит боту резерва."""

    def hello(self, online: int, jrn: GuestJrn | None, hook_foreign: bool) -> None: ...

    def online(self, n: int, jrn: GuestJrn | None) -> None: ...

    def tg_taken(self) -> None:
        """Вебхук поставлен; повторяется до подтверждения."""

    def back_req(self) -> None: ...

    def replica(self, blob: bytes) -> None: ...

    def blocks(self, addrs: Sequence[Addr4]) -> None: ...

    def webhook(self, state: WebhookState, since: Moment | None, error: SysText) -> None: ...

    def jro(self, e: int, at: Moment | None, *, rearm: bool = False, superseded: int = 0) -> None:
        """Гость уступил эпоху основе и не пишет (`e` — под какой эпохой) или снова пишет (`e = 0`); ответ на
        `takeover` (`rearm` — после «✍️ Вернуть запись гостю», `superseded` — правок хвоста заменено)."""

    def qcount(self, y: int, v: int, t: int) -> None: ...

    def jrn(self, word: Word) -> None:
        """Слова журнала: `jev`, `jcnt`, `jneed`, `jtail`, `jtail_ok`, `released`."""

    def bye(self) -> None: ...


class GuestSide(Protocol):
    """Что бот резерва говорит гостевому экземпляру."""

    def state(self, s: HostedState) -> None: ...

    def tg(self, go: bool, foreign: bool) -> None: ...

    def take_tg(self) -> None: ...

    def tg_retake(self) -> None: ...

    def blocks(self, addrs: Sequence[Addr4]) -> None: ...

    def quorum(self, l: str, members: Sequence[str], timing: TimingDigits, port: int, active: bool) -> None:
        """Состав линии основы, цифры её лидера, порт ответчика; `active` — кворум этой линии включён. Выключен —
        гость машины лидера не держит, на пробы не отвечает и ограждения кворума не несёт. Признак обязателен:
        слово без него не по форме."""

    def takeover(self, rearm: bool = False) -> None: ...

    def jrn(self, word: Word) -> None:
        """Слова журнала: `jev`, `jcnt`, `jack`, `jneed`, `jstale`, `jcack`, `jtail`, `jtail_ok`, `released`."""

    def stop(self) -> None: ...


__all__ = ["GuestSide", "HostSide"]
