"""_put.py — постановка принятой таблицы: одна на все случаи.

Правка списка, включение, сверка, смена состава сети другими модулями — все
идут сюда; `host_put` службы хоста больше ниоткуда не зовётся. Постановка,
заставшая в ядре идущую пробу, снимает её — и здесь же закрывает её запись:
«подтверждена», если шло подтверждение, иначе «оборвана» (или «срок вышел»,
если он уже вышел, а служба хоста пробу снять не успела). Закрывает тот, кто
узнал: такту закрытую запись остаётся только сообщить. Запись, ещё занятую
стартом, постановка не закрывает, а убирает: пробы для человека не было.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from awgbot.agent.firewall import _trial
from awgbot.agent.firewall._ports import Refused
from awgbot.core.fw.model import HostPut, HostSpec

if TYPE_CHECKING:
    from awgbot.agent.firewall.ops import Firewall


def put(fw: "Firewall", spec: HostSpec) -> HostPut:
    """Поставить таблицу принятой. Отказ службы хоста — `Refused`."""
    got = fw.p.core.host_put(spec)
    if got.try_ended:
        with fw.store.tx(immediate=True):
            rec = fw.store.trial()
            if rec is not None and _trial._starting(rec):
                # пробная таблица уже встала, а старт ещё не снял отметку: пробы для человека не было — о
                # её начале не сказано, итог отказом отдаёт сам старт; запись — прочь молча (как брошенную),
                # без итога в чат и без номера в последней
                fw.store.trial_put(None)
            elif rec is not None:
                # срок мог выйти, а служба хоста пробу ещё не сняла: тогда это «срок вышел», а не «оборвана»
                confirming = rec.get("phase") == _trial.CONFIRMING
                _trial.close(fw, rec, _trial.CONFIRMED if confirming else _trial.by_term(fw, rec))
    return got


def put_or_refuse(fw: "Firewall", spec: HostSpec) -> HostPut:
    """То же; отказ службы хоста — отказом модуля."""
    try:
        return put(fw, spec)
    except Refused as e:
        raise fw.refusal(e) from None
