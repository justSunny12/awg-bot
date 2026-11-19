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
- Счётчики. Дельты (`counts_note`) и операции держателя (`counter_op`) пишутся курсором вызывающего, без своей
  транзакции; дельты — только при включённом захвате и вне применения, метка месяца строки — значение ключа
  `last_monthly_reset` (ключ `traffic`, читается по соединению), нет его — календарный месяц по часам хоста.
  Аргументы операций — имена провода: `month` — `{"month": "ГГГГ-ММ"}`, `period` — `{"client_id": профиль}`,
  `tmerge` — `{"src": устройство, "dst": устройство}`; поле `t` события — первая таблица реестра с полем `counter`.
  Состояние пачек (`cnt_*` строки эпохи) пишется своей транзакцией под `synchronous = FULL`; первая пачка хоста —
  номер 1, строки `(s0, s1]`. `counts_apply`: повтор — `False` без транзакции записи; пачка с месяцем новее месяца
  последнего сброса получателя — `None` (не применена, `jrn_seen` не тронут); иначе портом `deltas_apply(строки,
  месяц)` — вызов на каждый месяц пачки по возрастанию (строки устройства 0 мимо), под `applying = 1` (дельты,
  которые порт отметит, не захватываются), `jrn_seen` той же транзакцией.
- Применение (`apply`) — своя транзакция ядра без имени владельца (`BEGIN IMMEDIATE`; пачка целиком из повторов —
  ответ без транзакции записи): строка эпохи заводится, если её нет; отвергнутое приёмом лежит в `jrn_events` под
  своим номером с `t = ""`, `op = "U"`, `k = "{}"` без образов (`Lost.why = "admit"`, в `done` не входит); не
  вставшее по таблице или ключу — в `done` и в `lost`. Операции над счётчиками — `month_replay(month)`,
  `period_replay(профиль)`, `merge(src, dst)` порта той же транзакцией. Ключи состояния пишутся в таблицу ключа по
  реестру сборки (не по общему реестру).
- Хвост. Сборка ставит `Ctx.finalize_held` — откат отложенного хвоста по точку без границы (`rearm(finalize_at=…)`;
  `Rearmed.finalized` — сколько откачено и отдано к отправке). `tail_finalize` и `rebase` включают
  `PRAGMA defer_foreign_keys` на транзакцию вызывающего (вне транзакции — начинают её) и проверяют ссылки после
  каждого события. Граница: `dropped_e = e`, `dropped_n` копится в пределах одной `e` (повторный шаг той же эпохи без
  отброшенного счёт не обнуляет). Закрытые ключи вставленных устройств хвоста к отправке — ключ `rsv_tail_keys`
  (JSON «открытый ключ → закрытый»); `keys_restore` — своей транзакцией ядра под отметкой применения.
- Перенос хвоста: моменты держателя — по событиям до начала переноса и `jrn_moments`; события, которые пишет сам
  перенос, получают момент события хвоста, но не позже `now`. Профиль и устройство строки сводки — по ссылкам реестра
  от таблиц `clients` и `devices`; значения `hidden` и значение ключа состояния — пусто и `secret`.
- Открытие (`opener().build(db, …)`) работает на соединении ядра этой сборки: процесс открытия собирает хранилище
  (`guest=True`, `keep_dir` — каталог журнала гостя) и сторону счётчиков `traffic` над файлом базы гостя и зовёт
  `opener()` этой сборки; `db` — файл базы её ядра (сверка — тот же файл на диске), иначе `OpenerFailed("store")`;
  база без таблиц журнала или состояния — тоже `store` (до любой записи); любой отказ внутри транзакции (порт
  счётчиков, отказ базы) — откат всего и `OpenerFailed("journal")`. Всё — одной
  транзакцией: `applied` снимка, `db_line` и `last_monthly_reset` из отметок, события, `jrn_seen` основы по `cb`,
  пачки (`a` из `keep_dir` после `cb`, `b` из `guest_dir`), строка эпохи (`capture = 1`, `applied = acked = fork_i`
  = точка, `cut`, `why` — `opened` или `opened_guest`), хвост гостя — `jrn_tail` состоянием `open` под номером
  записи плюс `1 << 48` (`tail_rows(("open",))` отдаёт номер записи), точка хвоста — `Opened.tail_f`. Эпоха резерва —
  отметка `Segments.epoch_mark()` каталога `keep_dir` той же линии (пишет её `epoch_mark_put` подпакета `journal`);
  метка снимка — `SnapMarks.moved_e/moved_upto` (`moved_upto = 0` — нет).
"""
from __future__ import annotations

from awgbot.agent.kernel.db import Kernel
from awgbot.agent.reserve.journal.store._ctx import Ctx
from awgbot.agent.reserve.journal.store._rows import Rows
from awgbot.agent.reserve.journal.store.admit import Admit
from awgbot.agent.reserve.journal.store.api import Counters
from awgbot.agent.reserve.journal.store.apply import ApplyPart
from awgbot.agent.reserve.journal.store.classes import Classes
from awgbot.agent.reserve.journal.store.counts import CountsPart
from awgbot.agent.reserve.journal.store.meta import MetaPart
from awgbot.agent.reserve.journal.store.opener import OpenerPart
from awgbot.agent.reserve.journal.store.own import OwnPart
from awgbot.agent.reserve.journal.store.rebase import RebasePart
from awgbot.agent.reserve.journal.store.role import RolePart
from awgbot.agent.reserve.journal.store.store import Store
from awgbot.agent.reserve.journal.store.tail import TailPart
from awgbot.agent.reserve.journal.store.triggers import TriggerPart
from awgbot.proto.owners import Registry


def build(kernel: Kernel, registry: Registry, counters: Counters, keep_dir: str, *, guest: bool) -> Store:
    classes = Classes(registry)
    ctx = Ctx(kernel=kernel, registry=registry, classes=classes, counters=counters, keep_dir=str(keep_dir),
              guest=guest)
    triggers = TriggerPart(ctx)
    kernel.on_connect(triggers.hook)
    rows = Rows(registry, classes)
    admit = Admit(rows)
    counts = CountsPart(ctx, rows)
    apply = ApplyPart(ctx, rows, admit)
    tail = TailPart(ctx, rows)
    ctx.finalize_held = tail.finalize_held
    return Store(ctx, meta=MetaPart(ctx), role=RolePart(ctx), own=OwnPart(ctx), triggers=triggers, counts=counts,
                 apply=apply, tail=tail, rebase=RebasePart(ctx, rows, admit),
                 opener=OpenerPart(ctx, apply, counts))


__all__ = ["build"]
