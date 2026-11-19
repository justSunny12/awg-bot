"""build.py — сборка пакета второму серверу (`package`): `Package` и чистая печать `Seal`.

    package = package.build.build(kernel, registry, keys, session, journal, record, engine, peers, devices, resolver,
                                  telegram, health, conf, clock=clock, mono=mono, data_dir=data_dir)
    seal = package.build.seal()

Аргументы по договору (`api.py`): `kernel: kernel.db.Kernel` — рабочая база (`copy_to` — снимок в реплику; сборка
подписывает `committed` на `on_commit`: коммит вида «данные» — отметка правки, если захват журнала выключен и писал не
только сам резерв или ядро — строки автоматов, ключи `st_reserve` и служебные записи ядра поводом не считаются;
коммит счётчиков и откат — тоже нет); `registry: proto.owners.Registry` — реестр, по которому чистится реплика (и
откуда берётся таблица состояния подпакета); `keys` — `k`, `m`, `gens`, `m_print`; `session` — `say`, `alive`
(`peer_st` подпакет берёт из проекции `SessionView`: там же момент последнего `st` и начало сессии); `journal:
journal.store.api.JournalStore` — `meta()` (захват), `durable()`, `counts_bn()`, `last_i()` (плановый снимок),
`load`/`meta` по курсору копии (отметки снимка), `segments()` (хранилище журнала второй стороны); `record` —
`envelope()` (конверт DNS под `M`); `engine: fsm.engine.Engine` — проекции `PairView` (пара есть — `linked`),
`SessionView`, `OutView`, `BackView`, `InView` и события `out` (`pkg:ok`, `pkg:bad`), `jrn_meta` (`word:pkg_ok` с
`SnapAck` после подтверждения снимка; `word:pkg` с `KeepSnap` после приёма снимка второй стороны); `peers` —
`package_image()` и `addrs(iface)` (второй адрес интерфейса — ответчик кворума: в образе его нет); `devices` —
`admin_addresses()`; `resolver` — `admin()`; `telegram` — `ui_export("menus")` (дескриптор читается и закрывается;
отказ — прежняя часть этого процесса, её нет — части нет); `health` — не зовётся (память под гостя считает
`pair/compat`); `conf: kernel.conf.Files` — `files()`, `broken()` (части настроек), `tz()` (пояс зоны), `get(PKG_MIN)`.

Сверх договора (ключевые): `clock: kernel.clock.Clock` — моменты (подтверждение, приём, срок планового снимка);
`mono` — монотонные часы: отметка правки (`BATCH_S` с последней правки), пакет в пути (`SENDING_STALE_S`), отступ
повтора, плановый срок — только по ним; `data_dir` — каталог данных агента (`reserve/guest.pkg`, каталог 0700, файл
0600). Необязательные швы: `state` — `kernel.state.State` таблицы ключей `rsv_pkg_*` (не назван — по реестру, владелец
`reserve`); `rnd() -> [0, 1)` — сдвиг планового срока ± 40 % и срока планового снимка (± 40 % от суток); `rand(n)` —
нонсы печати и `K` (`secrets.token_bytes`); `lists() -> {вид: строки}` — кэш общих списков (не назван — часть
`lists` пустая); `token() -> str | None` — токен бота установки для `conf.bot` (не назван — файла окружения в части
нет).

Что нужно знать сверх договора:
- такт: `due()` → `build()` → `send()`. `due()` в памяти помнит, что пора «по отметке правки» (не планово), и
  следующий `build()` без `force` собирает и без смены содержимого (как отметка до него); в базу `due()` не пишет;
  повтор `st` второй стороны и новая сессия различаются по `SessionView.peer_st_at` и `SessionView.since`;
- отметки «старт» сборка не ставит: зовёт `mark()` шаг старта модуля;
- пакет в пути — от удачного `build()` до `pkg_ok`/`pkg_bad`, неудачного `send()` или `SENDING_STALE_S`;
- `execute(PkgBuild, key)`: исход — `effect_done{PkgGone}` (ушёл; пакет уже в пути — его поколение; при журнале и
  без смены вне базы — `unchanged` с подтверждённым) или `pkg:bad{PkgBadBody(local=True, fault)}` (не собран — код
  сборки; ключей нет — `seal`; не ушёл — `other`). Исходы последних 32 ключей лежат в `rsv_pkg_sent`: повтор ключа
  после пересборки над той же базой — прежний исход без сборки;
- `pkg_ok` своего поколения: подтверждённый, `pkg:ok` и при журнале `word:pkg_ok` — одной транзакцией с записью;
- приём: `pkg_ok`/`pkg_bad{code}` второй стороне — словом сессии `say`; коды — `RecvFault`;
- реплика: копия во временном каталоге (0700) стирается в любом исходе; отказ — `PkgFailed("parts" | "store")`;
- секреты (ключи, токены, байты пакета) в отказы, исходы и строки журнала не идут.
"""
from __future__ import annotations

import random
import secrets
from typing import Final

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Files
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.agent.reserve.fsm.engine import Engine
from awgbot.agent.reserve.journal.store.api import JournalStore
from awgbot.agent.reserve.package import api, records
from awgbot.agent.reserve.package.make import Maker
from awgbot.agent.reserve.package.package import Package
from awgbot.agent.reserve.package.ports import Devices, Health, Lists, Mono, Peers, Resolver, Rnd, Telegram, Token
from awgbot.agent.reserve.package.receiver import Receiver
from awgbot.agent.reserve.package.replica import Replica
from awgbot.agent.reserve.package.seal import Rand, Seal
from awgbot.agent.reserve.package.sender import Sender
from awgbot.agent.reserve.record.api import Record
from awgbot.proto.owners import Registry

OWNER: Final = "reserve"


def build(kernel: Kernel, registry: Registry, keys: api.Keys, session: api.Session, journal: JournalStore,
          record: Record, engine: Engine, peers: Peers, devices: Devices, resolver: Resolver, telegram: Telegram,
          health: Health, conf: Files, *, clock: Clock, mono: Mono, data_dir: str, state: State | None = None,
          rnd: Rnd = random.random, rand: Rand = secrets.token_bytes, lists: Lists | None = None,
          token: Token | None = None) -> api.Package:
    del health                                            # память под гостя — у `pair/compat`
    if state is None:
        found = registry.find_state(records.SENT)
        if found is None:
            raise ValueError(f"ключа {records.SENT} нет в реестре")
        state = State(kernel, found.table, owner=OWNER, clock=clock)
    printer = Seal(rand)
    maker = Maker(keys=keys, journal=journal, record=record, peers=peers, devices=devices, resolver=resolver,
                  telegram=telegram, conf=conf, replica=Replica(kernel, registry, journal), seal=printer, state=state,
                  clock=clock, lists=lists, token=token)
    sender = Sender(maker=maker, kernel=kernel, engine=engine, session=session, journal=journal, conf=conf,
                    state=state, clock=clock, mono=mono, rnd=rnd)
    kernel.on_commit(sender.committed)
    receiver = Receiver(engine=engine, session=session, journal=journal, seal=printer, state=state, clock=clock,
                        data_dir=data_dir)
    return Package(sender=sender, receiver=receiver, maker=maker, state=state)


def seal() -> api.Seal:
    """Чистая печать (обе стороны и процесс открытия): нонсы — `secrets`."""
    return Seal(secrets.token_bytes)


__all__ = ["build", "seal"]
