"""put.py — постановка принятой таблицы: одна на все случаи.

Правка списка, включение, сверка, смена фактов соседей — все идут сюда; `fw.host_put` больше ниоткуда не
зовётся. Постановка, заставшая в ядре идущую пробу, снимает её — и здесь же закрывает её запись:
«подтверждена», если шло подтверждение, иначе «оборвана» (или «срок вышел», если он уже вышел, а служба
хоста пробу снять не успела). Запись, ещё занятую стартом, постановка не закрывает, а убирает: пробы для
человека не было — о её начале не сказано, итог отказом отдаёт сам старт.
"""
from __future__ import annotations

from awgbot.agent.firewall._core import Core
from awgbot.agent.firewall.trial import record
from awgbot.core.fw.model import HostPut, HostSpec


def put(c: Core, spec: HostSpec) -> HostPut:
    """Поставить таблицу принятой. Отказ службы хоста — `HostRefused` как есть."""
    got = c.host.put(spec)
    if got.try_ended:
        with c.store.tx(immediate=True):
            rec = c.store.trial()
            if rec is not None and record.starting(rec):
                c.store.trial_put(None)
            elif rec is not None:
                confirming = rec.get("phase") == record.CONFIRMING
                record.close(c, rec, record.CONFIRMED if confirming else record.by_term(c, rec))
    return got


__all__ = ["put"]
