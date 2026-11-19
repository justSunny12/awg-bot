"""record.py — смена DNS-записи процессом открытия и факт у авторитетного сервера.

Намерение (`record_try`) — до запроса: процесс, погибший после ответа провайдера, не оставит «запись не сменена».
Исход провайдера известен — сразу: явный отказ (`DnsApiError.known`) — `dns_provider`, «вручную» (`not_supported`) —
`dns_manual`. Исход не известен (сеть, срок, 5xx, ответ не разобран) — не «запись не сменена»: адрес уже у
авторитетного сервера — дальше как обычно, нет — `record_wait` и чтение факта не чаще `FACT_POLL_S` до срока
доставки правки провайдера (`apply_s` от `record_try`, последнее чтение — на самом сроке): появился — `record_set`,
нет — `record_timeout`. Исход известен и правка принята — `record_set`, затем факт до `TARGET_WAIT_S`
(`record_fact`). Токен провайдера дальше вызова `put` не живёт.
"""
from __future__ import annotations

import random
from typing import Callable, Protocol

from awgbot.agent.reserve.acts.model import OpenStep
from awgbot.agent.reserve.record.dnsapi.common import scrub
from awgbot.agent.reserve.record.model import DnsApiError, DnsConf
from awgbot.agent.reserve.take.proc.api import ProcDns, Steps
from awgbot.agent.reserve.take.proc.fail import Fail
from awgbot.agent.reserve.take.proc.model import FACT_POLL_S, TARGET_WAIT_S
from awgbot.proto.types import Addr4


class Changed(Protocol):
    """Отметка хода: запись сменена этим процессом (дальше отказ несёт `record_changed`)."""

    def record_changed(self) -> None: ...


def change(conf: DnsConf, target: Addr4, mark: Changed, *, dns: ProcDns, steps: Steps, mono: Callable[[], float],
           sleep: Callable[[float], None]) -> None:
    name = str(conf.name)
    limit = dns.apply_s(conf)
    deadline = mono() + limit
    steps.step(OpenStep(kind="record_try", record=name, target=str(target)))
    unknown = ""
    try:
        dns.put(conf, target)
    except DnsApiError as e:
        if e.fault == "not_supported":
            raise Fail("dns_manual") from None
        if e.known:                                       # текст провайдера — без токена и логина настройки
            detail = scrub(e.detail, conf)
            raise Fail("dns_provider", f"{e.fault}: {detail}" if detail else e.fault) from None
        unknown = e.fault
    except Exception as e:                                # noqa: BLE001 — ответ не дошёл или не разобран: исход не известен
        unknown = type(e).__name__
    del conf
    if unknown and not has(dns, name, target):
        steps.step(OpenStep(kind="record_wait", record=name, target=str(target), detail=unknown))
        if not wait(dns, name, target, deadline, mono=mono, sleep=sleep):
            raise Fail("record_timeout", unknown)
    mark.record_changed()
    steps.step(OpenStep(kind="record_set", record=name, target=str(target)))
    if not unknown and not wait(dns, name, target, mono() + TARGET_WAIT_S, mono=mono, sleep=sleep, first=False):
        raise Fail("record_fact")
    steps.step(OpenStep(kind="record_fact", record=name, target=str(target)))


def has(dns: ProcDns, name: str, target: Addr4) -> bool:
    """`target` среди адресов записи у авторитетного сервера; не прочиталось — нет (факта нет)."""
    try:
        got = dns.probe(name, target)
    except Exception:                                     # noqa: BLE001 — чтение не удалось: факта нет
        return False
    return got.fault is None and target in got.addrs


def wait(dns: ProcDns, name: str, target: Addr4, deadline: float, *, mono: Callable[[], float],
         sleep: Callable[[float], None], first: bool = True) -> bool:
    """Факт до `deadline` (монотонные часы): чтения не чаще `FACT_POLL_S` (сдвиг в пределах), последнее — на самом
    сроке. `first` — пауза до первого чтения (исход не известен — первое чтение уже было); иначе — читать сразу."""
    pause = first
    while True:
        if pause:
            left = deadline - mono()
            if left <= 0:
                return False
            sleep(min(left, random.uniform(*FACT_POLL_S)))
        pause = True
        if has(dns, name, target):
            return True
        if mono() >= deadline:
            return False


__all__ = ["Changed", "change", "has", "wait"]
