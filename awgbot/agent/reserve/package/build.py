"""build.py — сборка пакета второму серверу (`package`): `Package` и чистая печать `Seal`.

    package = package.build.build(kernel, registry, keys, session, journal, record, engine, peers, devices, resolver,
                                  telegram, conf, settings=settings, routing=routing, token=token, clock=clock,
                                  mono=mono, data_dir=data_dir)
    seal = package.build.seal()

Аргументы — по договору (`api.py`, раздел «Сборка»), протоколы соседей — `ports.py`. Сборка подписывает отметку
правки на коммиты ядра (`kernel.on_commit`), взводит плановый срок (первый плановый пакет — через
`reserve.pkg_minutes` ± 40 % от сборки) и читает захват журнала (`journal.meta()`) — до первого `due()`.

Что нужно знать сверх договора:
- такт: `due()` → `build()` → `send()`. `due()` в памяти помнит, что пора «по отметке правки» (не планово), и
  следующий `build()` без `force` собирает и без смены содержимого (как отметка до него); в базу `due()` не пишет;
- отметки «старт» сборка не ставит: зовёт `mark()` шаг старта модуля;
- исходы `execute` последних 32 ключей лежат в `rsv_pkg_sent`: повтор ключа после пересборки над той же базой —
  прежний исход без сборки;
- приём: `pkg_ok`/`pkg_bad{code}` второй стороне — словом сессии `say`;
- реплика: копия во временном каталоге (0700) стирается в любом исходе; отказ — `PkgFailed("parts" | "store")`;
- секреты (ключи, токены, байты пакета) в отказы, исходы и строки журнала не идут.
"""
from __future__ import annotations

import random
import secrets
from typing import Final

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.agent.reserve.fsm.engine import Engine
from awgbot.agent.reserve.journal.store.api import JournalStore
from awgbot.agent.reserve.package import api, records
from awgbot.agent.reserve.package.disk import Bases
from awgbot.agent.reserve.package.make import Maker
from awgbot.agent.reserve.package.package import Package
from awgbot.agent.reserve.package.ports import (BotToken, ConfFiles, Devices, Mono, Peers, Resolver, Rnd, Routing,
                                                Telegram)
from awgbot.agent.reserve.package.receiver import Receiver
from awgbot.agent.reserve.package.replica import Replica
from awgbot.agent.reserve.package.seal import Rand, Seal
from awgbot.agent.reserve.package.sender import Sender
from awgbot.agent.reserve.record.api import Record
from awgbot.proto.owners import Registry

OWNER: Final = "reserve"


def build(kernel: Kernel, registry: Registry, keys: api.Keys, session: api.Session, journal: JournalStore,
          record: Record, engine: Engine, peers: Peers, devices: Devices, resolver: Resolver, telegram: Telegram,
          conf: Conf, *, settings: ConfFiles, routing: Routing, token: BotToken, clock: Clock, mono: Mono,
          data_dir: str, state: State | None = None, rnd: Rnd = random.random,
          rand: Rand = secrets.token_bytes) -> api.Package:
    if state is None:
        found = registry.find_state(records.SENT)
        if found is None:
            raise ValueError(f"ключа {records.SENT} нет в реестре")
        state = State(kernel, found.table, owner=OWNER, clock=clock)
    printer = Seal(rand)
    bases = Bases(data_dir)
    maker = Maker(keys=keys, journal=journal, record=record, peers=peers, devices=devices, resolver=resolver,
                  telegram=telegram, conf=conf, settings=settings, routing=routing, token=token,
                  replica=Replica(kernel, registry, journal), seal=printer, state=state, clock=clock, bases=bases)
    sender = Sender(maker=maker, kernel=kernel, engine=engine, session=session, journal=journal, conf=conf,
                    state=state, clock=clock, mono=mono, rnd=rnd, bases=bases)
    kernel.on_commit(sender.committed)
    receiver = Receiver(engine=engine, session=session, journal=journal, seal=printer, state=state, clock=clock,
                        data_dir=data_dir)
    return Package(sender=sender, receiver=receiver, maker=maker, state=state, bases=bases)


def seal() -> api.Seal:
    """Чистая печать (обе стороны и процесс открытия): нонсы — `secrets`."""
    return Seal(secrets.token_bytes)


__all__ = ["build", "seal"]
