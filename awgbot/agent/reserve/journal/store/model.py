"""model.py — типы хранилища журнала данных резерва (`journal/store`): строка эпохи, событие журнала, пачка
счётчиков, итоги применения, переноса хвоста и открытия по журналу.

Классы данных и ссылки таблиц хранилище берёт из реестра владения (`proto/owners.toml`: поля `jrn`, `rows`, `id`,
`refs`, `unique`, `quiet`, `hidden`, `sole_child`, `trim`, `tail`, `counter`, `history`); своих перечней таблиц и
колонок здесь нет. Образ строки события — канонический JSON, как он лежит в `jrn_events` (ключ строки, новые и
прежние значения колонок): хранилище его пишет и разбирает, остальные подпакеты возят как есть.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.reserve.model import FenceWhy
from awgbot.agent.reserve.res.model import JrnRole
from awgbot.agent.wire.pair.jrn import JrnLine
from awgbot.proto.types import Max, Min, Moment

Num = Annotated[int, Min(0)]                             # номер события, пачки или строки счётчиков; 0 — нет
Epoch = Annotated[int, Min(0)]
Table = Annotated[str, Max(64)]                          # имя таблицы базы (или имя состояния на проводе)
Column = Annotated[str, Max(64)]
Image = Annotated[str, Max(1 << 20)]                     # образ строки: канонический JSON «колонка → значение»
At = Annotated[str, Max(40)]                             # момент решения строкой, как его записала сторона: разбор —
                                                         # у сравнения, не разобралось — «не сравнить»
RoleWhy = Annotated[str, Max(48)]                        # код факта перехода роли (`jrn_meta.why`): только диагностика

# операция события: вставка, правка, удаление строки; операции держателя над счётчиками (сброс месяца, сброс
# периода, сложение пары переезда) — их смысл у `traffic`, журнал их возит
Op = Literal["I", "U", "D", "month", "period", "tmerge"]
CounterOp = Literal["month", "period", "tmerge"]
COUNTER_OPS: Final[frozenset[str]] = frozenset({"month", "period", "tmerge"})

# хвост старой эпохи: hold — отложен до точки расхождения (правки в базе); wait — откачен в базе, ждёт отправки
# держателю; open — хвост гостя из открытия по журналу (переносит гость сам после старта)
TailState = Literal["hold", "wait", "open"]
Holder = Literal["self", "peer"]

SEG_MAX: Final = 1024 * 1024                             # байт сегмента событий на диске; дальше — новый сегмент
EVENTS_PAGE: Final = 256                                 # событий за одно чтение по умолчанию


@dataclass(frozen=True)
class JrnMeta:
    """Строка эпохи: эпоха линии, держатель, роль этой базы и причины ограждения (`fence` — роль `fenced`, пока
    причин больше нуля), когда и почему сменилась, работает ли захват, последнее применённое и подтверждённое,
    точка расхождения. `cut` — граница решений бывшей основы (только в базе гостя, открытого аварийным кодом: момент
    запуска процесса открытия по часам резерва); `dropped_e`, `dropped_n` — у бывшей основы: под эпохой гостя
    `dropped_e` отброшено `dropped_n` её решений хвоста (0 — не было). `absent` — таблиц журнала в базе нет (база
    без схемы журнала): хранилище само сверило `sqlite_master`, поля по умолчанию."""
    epoch: Epoch
    holder: Holder
    role: JrnRole
    fence: tuple[FenceWhy, ...]
    changed_at: Moment | None
    why: RoleWhy
    capture: bool
    applied: Num
    acked: Num
    fork: Num
    cut: Moment | None = None
    dropped_e: Epoch = 0
    dropped_n: Num = 0
    absent: bool = False


@dataclass(frozen=True)
class JrnEvent:
    """Событие журнала: номер и эпоха держателя, таблица, операция, ключ строки и образы новых (`c`) и прежних (`o`)
    значений, момент решения по часам записавшей стороны. У операций над счётчиками `k` — их аргументы."""
    i: Num
    e: Epoch
    t: Table
    op: Op
    k: Image
    c: Image | None = None
    o: Image | None = None
    at: At = ""


@dataclass(frozen=True)
class CntRow:
    """Свёртка дельт одного устройства за месяц сброса: приросты и наибольшее рукопожатие (секунды эпохи; `None` —
    не было)."""
    month: Annotated[str, Max(7)]
    device: Num
    rx: Num
    tx: Num
    rf_rx: Num
    rf_tx: Num
    hs: Num | None = None


@dataclass(frozen=True)
class CntBatch:
    """Пачка счётчиков хоста: номер пачки (подряд по одной), строки `jrn_counts` с `s0 + 1` по `s1` включительно и их
    свёртка. Хост — линия и сторона (`<линия>:a` — основа, `:b` — гость)."""
    host: Annotated[str, Max(24)]
    bn: Num
    s0: Num
    s1: Num
    rows: Annotated[tuple[CntRow, ...], Max(65536)]


# почему событие не встало при применении: no_table — таблицы у применителя нет; unique — уникальность; foreign_key
# — ссылка на строку, которой нет; admit — приём отверг (таблица, колонки или строка не из тех, что отправитель
# этого направления вправе захватывать; номер не теряется — записывается без образа); other — прочий отказ базы
LostWhy = Literal["no_table", "unique", "foreign_key", "admit", "other"]


@dataclass(frozen=True)
class Lost:
    i: Num
    t: Table
    why: LostWhy


@dataclass(frozen=True)
class Applied:
    """Итог пачки событий держателя: последний номер; сколько применено (повторы с номером не больше `applied`
    пропущены); какие не встали."""
    last: Num
    done: Num
    lost: Annotated[tuple[Lost, ...], Max(4096)]


# строка сводки переноса хвоста (вид каталога `tail_row`): column — спор по колонке; delete — правка против удаления;
# unique — вставка заняла уникальное; gone — строки уже нет; failed — не встало (ссылка на снятую строку, отказ
# базы). won — чьё значение осталось
TailKind = Literal["column", "delete", "unique", "gone", "failed"]


@dataclass(frozen=True)
class TailRow:
    """Спорное переноса: вид, чьё осталось, таблица и колонка, значения хвоста и держателя (секретные — пусто,
    `secret`), профиль и устройство строки (номера; имена — у бота), имя записи без профиля, кто занял уникальное."""
    kind: TailKind
    won: Literal["holder", "tail"]
    table: Table
    col: Column | None = None
    secret: bool = False
    tail: Annotated[str, Max(256)] | None = None
    kept: Annotated[str, Max(256)] | None = None
    profile: Num | None = None
    device: Num | None = None
    name: Annotated[str, Max(64)] | None = None
    taken_device: Num | None = None
    taken_profile: Num | None = None


@dataclass(frozen=True)
class Report:
    """Итог переноса хвоста поверх базы держателя: перенесено (и выигравшие спор), пропущено (данные хоста, сбросы
    по времени, таблицы нет, отвергнутое приёмом), спорное."""
    moved: Num
    skipped: Num
    disputed: Annotated[tuple[TailRow, ...], Max(65536)]


@dataclass(frozen=True)
class TailCut:
    """Итог шага готовности хвоста бывшей основы: событий по точку у держателя уже есть — прочь из хвоста (`known`);
    откачено и отдано к отправке (`sent`); откачено и отброшено границей `cut` (`dropped`)."""
    known: Num
    sent: Num
    dropped: Num


@dataclass(frozen=True)
class Rearmed:
    """Гость снова держатель: строка эпохи после перехода и сколько отложенного хвоста откачено по точке."""
    meta: JrnMeta
    finalized: Num


@dataclass(frozen=True)
class SnapMarks:
    """Отметки журнала из снимка в пакете (`pkg{jrn}` и часть `jrn`): линия, эпоха, номер последнего учтённого
    события, строка и пачка счётчиков, учтённые снимком, месяц сброса, сброс."""
    line: JrnLine
    e: Epoch
    i: Num
    cs: Num
    cb: Num
    month: Annotated[str, Max(7)]
    reset: bool
    moved_e: Epoch = 0                                   # журнал гостя этой эпохи уже перенесён в снимок …
    moved_upto: Num = 0                                  # … по этот номер: открытие не кладёт его второй раз


@dataclass(frozen=True)
class EpochMark:
    """Отметка эпохи линии, известной стороне, в каталоге сегментов (`Segments.epoch_mark`): линия и эпоха."""
    line: JrnLine
    e: Epoch


@dataclass(frozen=True)
class Opened:
    """Итог сборки базы гостя по журналу: эпоха и роль, точка (последнее событие основы в базе гостя), сколько
    событий основы и гостя легло, пачек, не вставших; разрыв (первый недостающий номер и сколько за ним не взято);
    отложенный хвост гостя к переносу и не применённый хвост основы; граница `cut`, положенная в строку эпохи.
    `tail_f` — точка хвоста гостя: его записи прежней эпохи после этого номера отложены в `jrn_tail` (`open`) и, когда
    гость их перенесёт, снимаются с его диска (`Segments.drop_events_after`); хвоста нет — 0."""
    epoch: Epoch
    role: Literal["holder", "following"]
    fork: Num
    events: Num
    guest_events: Num
    counts: Num
    lost: Num
    gap: Num
    gap_n: Num
    guest_tail: Num
    base_tail: Num
    guest_gap_n: Num
    cut: Moment | None = None
    tail_f: Num = 0


# ── отказы кодами ────────────────────────────────────────────────────────────
# сторож хвоста отменил переход, ничего не изменилось: wait_clash — уступка эпохи затёрла бы неперенесённый хвост
# к отправке под теми же номерами; holder_here — держатель уже здесь; not_after_fork — отложенный хвост не сразу после
# точки; events_after_fork — в журнале события после точки
TailClashWhy = Literal["wait_clash", "holder_here", "not_after_fork", "events_after_fork"]


class TailClash(Exception):
    def __init__(self, why: TailClashWhy) -> None:
        super().__init__(why)
        self.why: TailClashWhy = why


# запись журнала не открылась: cut — оборвана; form — не запись журнала, вид или длина не те; key — не тот ключ или
# порча; version — другая версия записи; line — линия не та
RecordWhy = Literal["cut", "form", "key", "version", "line"]


class RecordBroken(Exception):
    def __init__(self, why: RecordWhy) -> None:
        super().__init__(why)
        self.why: RecordWhy = why


# сборка базы гостя не прошла: store — база не та (не файл ядра сборки) или не размечена схемой журнала и состояния,
# ничего не тронуто; journal — отказ внутри транзакции сборки (порт счётчиков, база), всё откачено
OpenerWhy = Literal["store", "journal"]


class OpenerFailed(Exception):
    def __init__(self, why: OpenerWhy) -> None:
        super().__init__(why)
        self.why: OpenerWhy = why


__all__ = ["Applied", "At", "COUNTER_OPS", "CntBatch", "CntRow", "Column", "CounterOp", "EpochMark", "OpenerFailed",
           "OpenerWhy",
           "RecordBroken", "RecordWhy", "TailClash", "TailClashWhy", "EVENTS_PAGE", "Epoch", "Holder", "Image",
           "JrnEvent", "JrnMeta", "Lost", "LostWhy", "Num", "Op", "Opened", "Rearmed", "Report", "RoleWhy", "SEG_MAX",
           "SnapMarks", "Table", "TailCut", "TailKind", "TailRow", "TailState"]
