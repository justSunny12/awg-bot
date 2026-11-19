"""model.py — типы пакета второму серверу и реплики (`package`): собранный, отправленный и принятый пакет, коды
отказов, пределы, объект вызова действия автомата и тела его исходов.

Пакет — шифротекст частей (`wire.pair.pkg.PARTS`) под ключом пакета `K`, `K` — под ключом переезда `M`, конверт
настройки DNS-записи — под `M`; открытый заголовок (метка, версия записи, поколения пакета и `M`) и отпечаток. Секретов
(ключей, токена провайдера, самих байтов пакета) в этих типах нет: только поколения, отпечатки и размеры.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.reserve.model import EpisodeId
from awgbot.agent.reserve.res.model import PkgFault
from awgbot.agent.wire.pair.pkg import PKG_FORMAT
from awgbot.agent.wire.pair.words import CHUNK_BYTES, MAX_CHUNKS, PkgJrn
from awgbot.core.zone.model import DB_SIZE_CEIL
from awgbot.proto.types import Bytes, Max, Min, Moment, SysText

Gen = Annotated[int, Min(0)]                             # поколение пакета (растёт с каждой сборкой); 0 — нет
Print = Annotated[str, Max(64)]                          # отпечаток пакета (BLAKE2b, hex) — открыт
MPrint = Annotated[str, Max(16)]                         # отпечаток ключа переезда `M` — открыт

# ── сроки и пределы ──────────────────────────────────────────────────────────
BATCH_S: Final = 10                      # правка вне журнала: пакет — не раньше чем через столько секунд (пачка правок
                                         # — одним пакетом)
RETRY_MAX_S: Final = 300                 # отвергнутый пакет: повтор с отступа BATCH_S, удвоением до этого
SENDING_STALE_S: Final = 120             # отправка без ответа дольше — несостоявшейся
TIMER_JITTER: Final = 0.4                # плановый пакет — по сроку `reserve.pkg_minutes` со сдвигом ± 40 %
STEP: Final = 64 * 1024                  # добивка пакета нулями до ступени (размер не выдаёт содержимого)
MAX_SIZE: Final = MAX_CHUNKS * CHUNK_BYTES   # больше — не уложится в части канала пары (16 МБ)
MAX_DB: Final = DB_SIZE_CEIL             # реплика больше — заведомо мусор (тот же верх, что у хранилища гостя)
RECORD: Final = PKG_FORMAT               # версия записи пакета (одна форма)
SNAP_RECORD: Final = 2                   # версия записи снимка базы гостя `rep.bin` — своя

# что второй сервер ответил на целый пакет (`pkg_bad{code}`): parts — нет обязательной части или части не сложились;
# size — больше предела; print — поколение или отпечаток не сошлись с заголовком; format — не та версия записи или не
# пакет; store — на диск не лёг; busy — у него сейчас мой гость (зона занята: новый пакет сбил бы поколение возврата);
# other — прочее
RecvFault = Literal["parts", "size", "print", "format", "store", "busy", "other"]


@dataclass(frozen=True)
class PkgBuilt:
    """Пакет собран и ждёт отправки: поколение, отпечаток, отпечаток `M` (по нему второй сервер сверяет ящики кода),
    размер шифротекста и несжатой базы (по ней второй сервер ставит потолок памяти процесса открытия и хранилище
    гостя), частей канала; при журнале — открытая часть отметок снимка (`pkg{jrn}`)."""
    gen: Gen
    fp: Print
    mf: MPrint
    size: Bytes
    db_size: Bytes
    chunks: Annotated[int, Min(1), Max(MAX_CHUNKS)]
    jrn: PkgJrn | None = None


@dataclass(frozen=True)
class PkgSent:
    """Подтверждённый вторым сервером пакет: поколение, отпечаток, когда подтверждён; отметки журнала снимка."""
    gen: Gen
    fp: Print
    at: Moment
    jrn: PkgJrn | None = None


@dataclass(frozen=True)
class PkgIn:
    """Пакет второго сервера у меня (`reserve/guest.pkg`, 0600): поколение и отпечаток, размер, когда принят,
    поколение и отпечаток её `M`, есть ли конверт DNS, размер её несжатой базы (0 — не назвала)."""
    gen: Gen
    fp: Print
    size: Bytes
    at: Moment
    m_gen: Gen
    mf: MPrint
    has_dns: bool
    db_size: Bytes


@dataclass(frozen=True)
class PkgTrouble:
    """Почему пакет сейчас не уходит — экрану: код, текст системы (отдельной строкой), с какого момента; отвергнутый
    вторым сервером — его код (`peer`)."""
    fault: PkgFault
    detail: SysText
    since: Moment | None
    peer: RecvFault | None = None


# ── действие автомата `out` и его исходы ─────────────────────────────────────
@dataclass(frozen=True)
class PkgBuild:
    """`Call(PkgBuild(…))` автомата `out` на шаге `pkg` переезда: свежий пакет вне очереди и сразу второму серверу.
    `force` — собрать, даже если отпечаток содержимого не менялся (без журнала); при журнале снимок собирается, только
    если изменилось что-то вне базы (события у второго сервера и так все)."""
    episode: EpisodeId
    force: bool = True


# имена исходов-событий: `effect_done` — пакет ушёл (или не нужен: `unchanged`), `pkg:bad` — не собран, не ушёл или
# отвергнут; `pkg:ok` — второй сервер подтвердил (по слову `pkg_ok`, не исходом действия)
DONE: Final = "effect_done"
PKG_OK: Final = "pkg:ok"
PKG_BAD: Final = "pkg:bad"


@dataclass(frozen=True)
class PkgGone:
    """Тело `effect_done` действия `PkgBuild`: какое поколение ушло; `unchanged` — снимок не нужен (вне базы ничего не
    менялось), второй сервер держит прежний подтверждённый."""
    gen: Gen
    fp: Print
    unchanged: bool = False


@dataclass(frozen=True)
class PkgAck:
    """Тело `pkg:ok`: подтверждённое поколение и отпечаток."""
    gen: Gen
    fp: Print


@dataclass(frozen=True)
class PkgBadBody:
    """Тело `pkg:bad`: `local` — не собран или не ушёл здесь (код `PkgFault`); иначе — отказ второго сервера
    (`peer`). Текста системы в событии нет — он в `PkgTrouble`."""
    gen: Gen
    local: bool
    fault: PkgFault | None = None
    peer: RecvFault | None = None


class PkgFailed(Exception):
    """Пакет не собран: код и текст системы (без секретов: ни ключей, ни токена, ни байтов пакета)."""

    def __init__(self, fault: PkgFault, detail: str = "") -> None:
        super().__init__(fault)
        self.fault: PkgFault = fault
        self.detail = detail


__all__ = ["BATCH_S", "DONE", "Gen", "MAX_DB", "MAX_SIZE", "MPrint", "PKG_BAD", "PKG_OK", "PkgAck", "PkgBadBody",
           "PkgBuild", "PkgBuilt", "PkgFailed", "PkgGone", "PkgIn", "PkgSent", "PkgTrouble", "Print", "RECORD",
           "RETRY_MAX_S", "RecvFault", "SENDING_STALE_S", "SNAP_RECORD", "STEP", "TIMER_JITTER"]
