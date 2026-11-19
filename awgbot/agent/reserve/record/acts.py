"""acts.py — исполнитель действий автомата `record`: смена записи у провайдера (`DnsPut`), проба записи у
авторитетного сервера (`DnsProbe`), резолв своего адреса (`OwnIp`). Исход — событие тому же автомату.

Идемпотентность по ключу действия: исход запоминается в ключе `rsv_dns` (`done`, последние `store.DONE_KEEP`) до
ответа движку; повтор под тем же ключом — в том числе после перезапуска агента и новой сборки над той же базой —
отдаёт прежний исход и в сеть не идёт. Окно «провайдер принял — исход ещё не записан» (перезапуск ровно в нём)
даёт второй запрос с тем же адресом: смена записи на тот же адрес безвредна.

Явный отказ провайдера (`DnsApiError.known`) — `refused`, исход известен; прочее (сеть, 5xx, ответ не разобран,
бюджет вызова вышел) — `unknown` со сроком провайдера `apply_s`: провайдер мог правку принять, факт читается у
авторитетного сервера. Не прочитано у авторитетного сервера — проба с кодом (`fault`), а не «записи нет». Секретов в
исходах нет: текст системы вычищен провайдером.
"""
from __future__ import annotations

import logging
from typing import Final, Literal

from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.record.addr import Addrs
from awgbot.agent.reserve.record.model import (AUTH_FAULT, EV_OWN_IP, EV_PROBE, EV_PUT, DnsApiError, DnsProbe,
                                               DnsProbed, DnsPut, DnsPutDone, OwnIp, OwnIpGot)
from awgbot.agent.reserve.record.parts import Parts, provider_of
from awgbot.agent.reserve.record.store import Done, Rec
from awgbot.common.dnsauth import DnsFault
from awgbot.proto.types import Addr4

log = logging.getLogger("awgbot.agent.reserve")


def event_of(done: Done) -> Event:
    if isinstance(done, DnsPutDone):
        return Event(EV_PUT, done)
    if isinstance(done, DnsProbed):
        return Event(EV_PROBE, done)
    return Event(EV_OWN_IP, done)


class Acts:
    def __init__(self, parts: Parts, addrs: Addrs) -> None:
        self._p: Final = parts
        self._addrs: Final = addrs

    def execute(self, op: DnsPut | DnsProbe | OwnIp, key: str) -> Event:
        known = self._p.store.get().outcome(key)
        if known is not None:
            return event_of(known)
        done: Done
        if isinstance(op, DnsPut):
            done = self.put(op)
        elif isinstance(op, DnsProbe):
            done = self.probe()
        elif isinstance(op, OwnIp):
            host, ip = self._addrs.own_resolved()
            done = OwnIpGot(host=host, ip=ip)
        else:
            raise TypeError(f"действие {type(op).__name__} — не автомата record")

        def keep(rec: Rec) -> Rec:
            return rec.with_done(key, done)

        self._p.change(keep)
        return event_of(done)

    def put(self, op: DnsPut) -> DnsPutDone:
        name = self._p.name()
        if not name:                                      # вместо имени адрес — записи нет, менять нечего
            return DnsPutDone(to=op.to, why=op.why, outcome="refused", fault="not_supported")
        rec = self._p.store.get()
        code = provider_of(rec)
        provider = self._p.provider(code)
        try:
            provider.put(self._p.conf(rec, name), op.to)
        except DnsApiError as e:
            outcome: Literal["refused", "unknown"] = "refused" if e.known else "unknown"
            log.warning("резерв: смена записи на %s (%s) — %s: %s", op.to, code, outcome, e.fault)
            return DnsPutDone(to=op.to, why=op.why, outcome=outcome, fault=e.fault, detail=e.detail,
                              apply_s=provider.apply_s)
        log.info("резерв: запись %s — провайдер принял смену на %s", name, op.to)
        return DnsPutDone(to=op.to, why=op.why, outcome="ok", apply_s=provider.apply_s)

    def probe(self) -> DnsProbed:
        name = self._p.name()
        if not name:
            return DnsProbed(name="", addrs=(), ttl=0, at=self._p.clock.moment(), fault="bad_name")
        try:
            addrs, ttl = self._p.auth(name)
        except DnsFault as e:
            return DnsProbed(name=name, addrs=(), ttl=0, at=self._p.clock.moment(), fault=AUTH_FAULT[e.code])
        return DnsProbed(name=name, addrs=tuple(Addr4(a) for a in addrs), ttl=int(ttl), at=self._p.clock.moment())


__all__ = ["Acts", "event_of"]
