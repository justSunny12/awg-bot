"""qback_model.py — типы автомата `quorum_back` (кандидат своей линии в отъезде): данные строки, снимок фактов,
закрытый перечень событий таблицы, тело такта машины. Общие типы кворума — `quorum/model.py`; запись обязательств
(`Took`) и тело ответа шлюза (`TakeReply`) — те же, что у `quorum_cand` (`cand_model.py`).

В отъезде лидер моей линии — мой гостевой экземпляр у второго сервера (клон). Этот сервер — кандидат о нём: машина
`agent/quorum.Candidate` считает «нет» своего голосующего о клоне и своих шлюзов (их `qview{t: r}` по каналу
конфигурации). «Нет» большинством дольше `T_up` — решение «забираю своих»: `qtake{e}` своим шлюзам, подтверждений
большинство — событие `quorum:back` автомату `back` (аварийный возврат). Решение и обязательства шлюзов переживают
перезапуск полями строки (`taking`, `took`).

Стадий решения две (`views.Taking.stage`): `confirm` — жду подтверждений; `opened` — событие возврату ушло. Решение
держится (его не снимают ни шаг `Rel` машины, ни сверка «машины нет»), пока стадия `opened` и строка `back` не в
покое: возврат идёт. Возврат состоялся (`out` ушёл из `away`) — решение и обязательства сняты без `qrel`: эпоха
e + 1 у шлюзов стала фактом. Возврат не пошёл либо сорвался (стадия `opened`, а `back` снова `idle` при `out` —
`away`) — решение снято, шлюзам `qrel{e}`.

Состояние у строки одно (`QBACK_STATES`): смена состояния строки снимает её ждущие действия, а слово `qrel` снятого
решения должно пережить любой следующий переход. Отъезд и возврат автомат читает фактами (`out`, `back`), а не
состоянием строки. Срока строки (`Row.due`) у автомата нет. Событий соседей автомат не принимает. Перечень событий
для движка — `get_args(QBackTableEvent)`.

Чего у кандидата своей линии нет: просьбы лидеру, точек ключа кворума, окна аварийного кода, уведомления о ничьей
(ничья о клоне — строка журнала стороны), паузы, отметки удержания в пробах.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.quorum.model import Confirm, Rel, Take, Tally
from awgbot.agent.reserve.fsm.views import BackState, OutState, Taking
from awgbot.agent.reserve.quorum.cand_model import TakeReply, Took
from awgbot.agent.wire.quorum.nodes import Side
from awgbot.proto.types import Min, Moment

QBACK_STATES: Final[tuple[str, ...]] = ("watch",)
QBACK_RETRY_S: Final = 60                # возврат по решению не пошёл либо сорвался — новое решение не раньше

QBackTableEvent = Literal[
    "tick:quorum",                       # такт `reserve.quorum`: шаг `refresh` (тело — `model.QuoTick`)
    "tick:quorum_back",                  # такт машины кандидата своей линии (тело — `QBackTick`)
    "gw:qtake_ok",                       # свой шлюз подтвердил «забираю» (канал конфигурации; тело — `TakeReply`)
    "gw:qtake_no",                       # свой шлюз отказал в подтверждении (тело — `TakeReply` с причиной)
]


@dataclass(frozen=True)
class QBackData:
    """Данные строки `quorum_back`: решение «забираю своих» (`taking` — `views.Taking`: эпоха решения, узлы, кому
    ушёл `qtake`, стадия `confirm` / `opened`, подтвердившие, номер круга; поля `paused` и `busy` не используются —
    ложь и ноль); обязательства (`took` — кому ушёл `qtake{e}`: им же `qrel{e}`, если решение снято либо возврат не
    пошёл); начало большинства «нет» на момент решения (`no_since`); когда возврат по прошлому решению не пошёл либо
    сорвался (`failed_at`: новое решение — не раньше `QBACK_RETRY_S` от него; состоявшийся возврат отметку снимает)."""
    taking: Taking | None = None
    took: Took | None = None
    no_since: Moment | None = None
    failed_at: Moment | None = None


@dataclass(frozen=True)
class QBackFacts:
    """Снимок фактов `quorum_back`: пара есть; своя линия (`side`); состояния соседей — `out` (`OutView.state`) и
    `back` (`BackView.state`), той же транзакцией; эпоха своего голосующего о клоне (`own_e` — `OwnSeen.epoch`
    интерфейса `probe_iface(side, "r")`; голосующего нет — `None`: решения нет); машина кандидата своей линии есть в
    памяти процесса (`exists`). Состава линии и причин «кворум выключен» в снимке нет: по ним живёт машина (её
    держатель), а правилам хватает того, есть ли она."""
    paired: bool
    side: Side | None
    out: OutState
    back: BackState
    own_e: Annotated[int, Min(0)] | None
    exists: bool


@dataclass(frozen=True)
class QBackTick:
    """Тело `tick:quorum_back`: один шаг машины (`Rel`, `Confirm`, `Take` — по событию на шаг, в порядке шагов её
    `tick`) либо сверка без шага (`step` — `None`: раз в такт `reserve.quorum`, после событий шагов). Шаг `Ask`
    событием не идёт — слово `qask` шлёт сторона; шаг `Tie` тоже. К шагу — счёт (`tally`: событию `quorum:back` —
    «видят `len(tally.yes)` из `v`», где `v` — узлов в счёте: `yes`, `no` и `silent` вместе), начало большинства
    «нет» часами стены (`no_since`), идёт ли в машине подтверждение (`confirming`) и решено ли (`decided`) — всё
    после шага. В строке решение в стадии `confirm` есть, а в машине его нет (`confirming` и `decided` ложны) —
    процесс перезапущен либо машина создана заново: решение снимается, как при `Rel`."""
    step: Rel | Confirm | Take | None
    tally: Tally
    no_since: Moment | None
    confirming: bool
    decided: bool


__all__ = ["QBACK_RETRY_S", "QBACK_STATES", "QBackData", "QBackFacts", "QBackTableEvent", "QBackTick", "TakeReply",
           "Took"]
