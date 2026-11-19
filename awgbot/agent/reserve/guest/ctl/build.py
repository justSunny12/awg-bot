"""build.py — сборка локального канала бот резерва ↔ гостевой экземпляр: два конца над швом транспорта и исполнитель
действия `GuestSay` движка.

    end = ctl.build.host_end(conn, side)       # у бота резерва: side исполняет HostSide, end.peer — GuestSide
    end = ctl.build.guest_end(conn, side)      # у гостя: side исполняет GuestSide, end.peer — HostSide
    engine.executor(GuestSay, ctl.build.say_executor(end))    # end — конец бота резерва

Что нужно знать сверх договора:
- `conn` — соединение вида `session.api.Conn` (слушатель агента или клиент гостя создают его сами; конец его не
  открывает и не переподключает), потолок строки — `model.LINE_MAX`, а не предел канала пары. Слово — одна строка:
  `send(line)` получает строку с переводом строки на конце; `recv(timeout)` отдаёт строку (перевод строки на конце
  допустим), `None` — вторая сторона закрыла, `TimeoutError` — слова пока нет, `ValueError` — строка длиннее предела
  транспорта; строку длиннее `LINE_MAX` конец не разбирает и сам (оба случая — сессия закрывается). Отказ записи —
  `OSError` (в том числе `TimeoutError` срока записи транспорта): конец закрывается, зовущему `ConnectionError`;
- форма строки — кодек данных автоматов (`fsm/codec`) над `{"op": имя, "a": {аргумент: значение}}`; байты — записью
  `forms.Raw`; на приёме аргументы сверяются с аннотациями метода протокола своей стороны (`forms.bind`);
- `End.pump()` исполняет всё пришедшее в потоке зовущего и возвращается, когда слов нет (`recv(0.0)` — `TimeoutError`)
  или канал закрыт; `End.run(stop)` — шаг ожидания `ends.POLL_S`, на выходе (остановка, закрытие) соединение
  закрывается; `End.closed` — канал закрыт; `End.close()` — закрыть самому;
- слова журнала, которые конец исполняет: у бота резерва (от гостя) — `jev`, `jcnt`, `jneed`, `jtail`, `jtail_ok`,
  `released`; у гостя (от бота резерва) — ещё `jack`, `jstale`, `jcack`; вид — `KIND` типа слова;
- сбой исполнителя стороны закрывает сессию на любом конце (гость переподключается и говорит `hello` заново);
- `say_executor` отдаёт функцию `(действие, ключ) -> Event | None` в форме исполнителя движка (`Engine.executor`):
  `GuestSay(op, args)` — операция протокола `GuestSide` с аргументами по его подписи (недостающие необязательные —
  умолчанием) — вызовом этой операции у прокси гостя `end.peer`; операция не из протокола или аргументы не по
  подписи — `ValueError` (ошибка таблицы автомата, не «нет связи»); слово ушло — `Event("effect:guest_<op>",
  тело)`, тело у `tg` — `right.model.GuestTold(go, foreign)`, у прочих `None`; нет связи — `None` (действие ждёт
  повтора). Ключ идемпотентности слово не несёт: повтор
  действия движком — новое слово.
"""
from __future__ import annotations

from typing import Callable, Final

from awgbot.agent.reserve.fsm.table import Event, GuestSay
from awgbot.agent.reserve.guest.ctl import forms
from awgbot.agent.reserve.guest.ctl.api import GuestSide, HostSide
from awgbot.agent.reserve.guest.ctl.ends import End, Wire
from awgbot.agent.reserve.guest.ctl.peers import ToGuest, ToHost
from awgbot.agent.reserve.right.model import GuestTold
from awgbot.agent.reserve.session.api import Conn

HOST_OPS: Final = forms.ops_of(HostSide)
GUEST_OPS: Final = forms.ops_of(GuestSide)
# слова журнала, которые исполняет сторона: от гостя — его записи, хвост и ответы; от бота резерва — ещё ответы
# основы на записи гостя
HOST_JRN: Final = frozenset({"jev", "jcnt", "jneed", "jtail", "jtail_ok", "released"})
GUEST_JRN: Final = frozenset({"jev", "jcnt", "jack", "jneed", "jstale", "jcack", "jtail", "jtail_ok", "released"})
EFFECT: Final = "effect:guest_"


def host_end(conn: Conn, side: HostSide) -> End[GuestSide]:
    wire = Wire(conn, "локальный канал гостя")
    return End(wire=wire, conn=conn, peer=ToGuest(wire), side=side, ops=HOST_OPS,
               other=frozenset(GUEST_OPS) - frozenset(HOST_OPS), jrn=HOST_JRN, who="локальный канал гостя")


def guest_end(conn: Conn, side: GuestSide) -> End[HostSide]:
    wire = Wire(conn, "гость: локальный канал")
    return End(wire=wire, conn=conn, peer=ToHost(wire), side=side, ops=GUEST_OPS,
               other=frozenset(HOST_OPS) - frozenset(GUEST_OPS), jrn=GUEST_JRN, who="гость: локальный канал")


def say_executor(end: End[GuestSide]) -> Callable[[object, str], Event | None]:
    def run(effect: object, key: str) -> Event | None:
        del key
        if not isinstance(effect, GuestSay):
            raise TypeError(f"не GuestSay: {type(effect).__name__}")
        spec = GUEST_OPS.get(effect.op)
        if spec is None:
            raise ValueError(f"GuestSay: операции «{effect.op[:32]}» у гостя нет")
        args = forms.bind(spec, effect.args)
        if args is None:
            raise ValueError(f"GuestSay: аргументы «{effect.op}» не по подписи")
        if effect.op == "jrn" and str(getattr(type(args["word"]), "KIND", "")) not in GUEST_JRN:
            raise ValueError("GuestSay: слово журнала не гостю")
        try:
            getattr(end.peer, effect.op)(**args)
        except ConnectionError:
            return None
        body = GuestTold(go=bool(args["go"]), foreign=bool(args["foreign"])) if effect.op == "tg" else None
        return Event(EFFECT + effect.op, body)
    return run


__all__ = ["EFFECT", "GUEST_JRN", "GUEST_OPS", "HOST_JRN", "HOST_OPS", "guest_end", "host_end", "say_executor"]
