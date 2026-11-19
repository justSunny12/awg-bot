"""build.py — сборка хранилища журнала данных резерва.

`build(kernel, registry, counters, keep_dir, *, guest) -> Store`:
- `kernel: kernel.db.Kernel` — соединение и транзакции (журнал и данные — одна транзакция); `registry:
  proto.owners.Registry` — классы журнала таблиц и ключей состояния, условие общих строк, обрезка данных хоста, хвост,
  таблицы с портом счётчиков (читается один раз, при сборке; ключ-решение состояния с маской в форме — `ValueError`);
  `counters: api.Counters` — сторона `traffic` (сборка её не зовёт, держит для применения пачек); `keep_dir` — каталог
  сегментов второй стороны (`segments()` без аргумента); `guest` — сборка гостевого экземпляра: захват секретов и
  историй, свой журнал в `keep_dir` читается правилом эпох.
- Сборка базу не пишет и таблиц не создаёт: таблицы `jrn_*` — `schema.TABLES`, их заводит схема ядра вместе с
  остальными (`kernel.schema.create`/`ensure`); база без них — `meta()` отвечает `absent=True`, `load` — `None`.
- Триггеры запрета и захвата ставит обратный вызов `kernel.on_connect`, зарегистрированный сборкой: соединения,
  открытые до сборки, получают его при следующем `kernel.conn()` (запрос ядра) — отдельного шага не нужно. Если
  таблиц журнала на соединении ещё нет, вызов отвечает «рано»; после создания схемы — `kernel.rehook()`, и триггеры
  встают на это соединение сразу, на соединения других потоков — при их следующем запросе. Первое поставленное
  соединение процесса снимает отметку применения, оставшуюся в базе (`applying = 1`) по ошибке.
- Свежая база (схема создана, строки эпохи нет): `meta()` — эпоха 0, держатель `self`, роль `holder` (решения
  пишутся), захват выключен (`capture = False`: событий нет, пока журнал не включат `capture_put(True)`), ничего не
  применено и не подтверждено. Строку эпохи заводит первая запись: `save` строки автомата (движок на старте сохраняет
  начальную строку `jrn_meta`, `load` до этого — `None`, даже если строка эпохи уже есть), смена роли или включение
  захвата (`capture_put(True)` на свежей базе включает его сразу). Линию (`line()`) хранилище только читает —
  это `db_line` ядра, её кладёт схема ядра при создании базы (`kernel.schema.create`); нет — пусто.
- Смена роли идёт курсором транзакции вызывающего; переход эпохи досылается на диск пустой правкой строки эпохи
  под `synchronous = FULL` сразу после фиксации этой транзакции (`kernel.after_commit`, тот же поток; откат —
  ничего; несколько смен в одной транзакции — одна правка). Курсор не из транзакции ядра — правки нет.
- Моменты смены роли (`changed_at`) пишет SQL (UTC с поясом), моменты событий — триггеры захвата: часов сборке
  не нужно.
"""
from __future__ import annotations

from awgbot.agent.kernel.db import Kernel
from awgbot.agent.reserve.journal.store._ctx import Ctx
from awgbot.agent.reserve.journal.store.api import Counters
from awgbot.agent.reserve.journal.store.classes import Classes
from awgbot.agent.reserve.journal.store.meta import MetaPart
from awgbot.agent.reserve.journal.store.own import OwnPart
from awgbot.agent.reserve.journal.store.role import RolePart
from awgbot.agent.reserve.journal.store.store import Store
from awgbot.agent.reserve.journal.store.triggers import TriggerPart
from awgbot.proto.owners import Registry


def build(kernel: Kernel, registry: Registry, counters: Counters, keep_dir: str, *, guest: bool) -> Store:
    ctx = Ctx(kernel=kernel, registry=registry, classes=Classes(registry), counters=counters, keep_dir=str(keep_dir),
              guest=guest)
    triggers = TriggerPart(ctx)
    kernel.on_connect(triggers.hook)
    return Store(ctx, meta=MetaPart(ctx), role=RolePart(ctx), own=OwnPart(ctx), triggers=triggers)


__all__ = ["build"]
