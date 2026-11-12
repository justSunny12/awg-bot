"""
agentports_reserve.py — договор резерва для портов соседних модулей над прежним слоем.

Порт соседа (обновления, копии, переезд профилей, слоты, маршрутизация, устройства)
зовёт резерв договором, а не прежним именем на объекте сервисов. Исполнитель
договора собирается над тем же объектом, на котором порт собран, — у шлюза и у
сборки над одной базой тоже: тел резерва там нет, и договор отвечает «ничего», как
прежде отвечал `hasattr`. Состояния у исполнителя нет (всё — на объекте), поэтому
порту — свой экземпляр: порт не ждёт сборки агента и не знает, собран ли он.
Часы — те же, что у модулей агента прежнего слоя: «сейчас» берётся при каждом
обращении, подмена `timeutil.now` доходит.

Слова отказа, которые договор отдаёт кодом, порт строит прежними словами тела.
"""
from __future__ import annotations

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.reserve.ops import GATEWAY_CHANGE_WORDS, Reserve
from awgbot.util import timeutil


def of(services) -> Reserve:
    """Исполнитель договора резерва над `services`."""
    return Reserve(services, clock=Clock(now=lambda: timeutil.now()))


def refusal_error(refused) -> ServiceError | None:
    """Отказ записи решения (договор: `Refusal`) — словами тела отказа базы."""
    if refused is None:
        return None
    from awgbot.domain.services.reserve.away import AWAY_REFUSED
    return ServiceError(AWAY_REFUSED.format(name=refused.peer))


def gateway_change(words: str):
    """Причина смены поколения ключа словами места вызова (слоты снимают или
    заменяют шлюз) — кодом договора; тело запишет те же слова."""
    for code, said in GATEWAY_CHANGE_WORDS.items():
        if said == words:
            return code
    raise ValueError(f"причина смены шлюза не из договора: {words!r}")


def waiting(services, what: str) -> tuple[str, str] | None:
    """Ждём правки журнала — (`tail` | `journal`, отказ словами действия `what`): условия
    и их порядок решает отказчик обновления (`reserve_refuse_update_if_waiting`), слова —
    те же шаблоны, что у сторожа терминала (tools/rsvbusy); не ждём — `None`."""
    if not hasattr(services, "reserve_refuse_update_if_waiting"):
        return None
    try:
        services.reserve_refuse_update_if_waiting()
    except ServiceError:
        from awgbot.domain.services.reserve.journal.tail import C9_WAIT_REFUSED, OWN_TAIL_REFUSED
        name = services.reserve_peer_name()
        if services.reserve_tail_blocks():
            return "tail", OWN_TAIL_REFUSED.format(name=name, what=what)
        return "journal", C9_WAIT_REFUSED.format(name=name, what=what)
    return None
