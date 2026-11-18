"""_move.py — ресурсы хода: переезд, возврат, приём, что можно начать кнопкой, строка главной, гостевой экземпляр.
Импорт — через `reserve.res.model`."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Literal

from awgbot.agent.reserve.model import (Count, DropRefusal, Epoch, EpisodeId, EvictRefusal,
                                        ForceRefusal, Host, MergeWhy, MoveFail, MoveRefusal, OpenFail, PeerName,
                                        PultRefusal, RearmRefusal, RecordRefusal, ReturnRefusal, TakeBlock,
                                        UnpairRefusal)
from awgbot.agent.reserve.res.model._pair import Direction, InState, MoveKind, Seen
from awgbot.proto.types import Addr4, Moment, SysText

OutState = Literal["home", "leaving", "away", "returning"]
# шаг переезда — перечень договора (соответствие состояниям автомата `out` — тело, `reads/move.py`):
# data — обновляются данные для переезда; key — передаётся ключ; raising — второй сервер поднимает профили;
# record — ждём смену DNS-записи; handing — передаётся бот; handed — бот передан, ждём подтверждения
MoveStep = Literal["data", "key", "raising", "record", "handing", "handed"]
OpenBy = Literal["key", "share", "code"]   # чем открыт пакет: ключом основы / точками шлюзов / аварийным кодом
KeepKind = Literal["record", "serve", "relaunch", "tg"]


@dataclass(frozen=True)
class Outbound:
    """Мои пользователи: где они, с какого момента, шаг переезда и его срок, последний срыв, пересылка хвоста после
    возврата, рычаг «вернуть без …» выдан и ждёт слияния, подтверждено ли право отвечать словом Telegram."""
    state: OutState
    since: Moment | None
    step: MoveStep | None
    due: Moment | None
    failed: MoveFail | None
    peer_code: MoveFail | None = None      # к `peer_refused`, `clones_failed`
    merge_code: MergeWhy | None = None     # к `merge_failed`
    failed_error: SysText = ""
    relay_until: Moment | None = None
    forced: bool = False
    tg_checked: bool = True


@dataclass(frozen=True)
class Keep:
    """Приём сорвался после смены записи процессом открытия: что не доделано и почему."""
    kind: KeepKind
    why: MoveFail
    at: Moment | None


@dataclass(frozen=True)
class Inbound:
    """Пользователи второго сервера у меня: состояние, с какого момента, вид и чем открыт приём, срок шага,
    пересылка хвоста, бот второго сервера у меня (`tg`: forced — взят без её слова, wait — VPN без бота)."""
    state: InState
    since: Moment | None
    kind: MoveKind | None
    by: OpenBy | None
    due: Moment | None
    relay_until: Moment | None
    tg: Literal["forced", "wait"] | None
    tg_wait: MoveFail | None
    keep: Keep | None
    failed: MoveFail | None
    open_code: OpenFail | None = None      # к `open_failed`
    block: TakeBlock | None = None         # к `blocked`
    block_dir: Direction | None = None     # к `block = direction`
    failed_error: SysText = ""


@dataclass(frozen=True)
class Pult:
    """Пульт у основы: Telegram моего бота здесь, пользователи у второго сервера."""
    at: Moment
    giving: bool


@dataclass(frozen=True)
class Move:
    """Ход в обе стороны. `id` — эпизод: им помечены события хода (`live = move:<id>`)."""
    peer: PeerName
    id: EpisodeId
    out: Outbound
    inn: Inbound
    here: Count                            # устройств на связи здесь
    there: Count                           # и у второго сервера (по его `st`)
    record: Host
    target: Addr4 | None                   # цель записи при переезде — по последнему резолву адреса второго
    record_manual: bool
    pult: Pult | None
    peer_pult: bool                        # пульт у второго сервера: его бот у него, его пользователи у меня
    auto_block: TakeBlock | None           # почему автоматический переезд сюда сейчас не пойдёт
    auto_dir: Direction | None = None      # к `auto_block = direction`


# ── reserve.can: что можно начать кнопкой и данные диалогов ──────────────────
@dataclass(frozen=True)
class Can:
    """Запреты действий раздела — кодом (`None` — можно) и данные диалогов подтверждения. Одно чтение вместо пяти «почему
    нельзя»; действие всё равно проверяет заново."""
    peer: PeerName
    move: MoveRefusal | None
    move_dir: Direction | None             # к `move = direction`
    back: ReturnRefusal | None             # «↩️ Вернуть пользователей» у основы
    can_return: bool
    force: ForceRefusal | None             # «⚠️ Вернуть без …»
    force_minutes: Count                   # к `force = too_soon`
    evict: EvictRefusal | None             # «↩️ Вернуть всё на …» у резерва
    pult_give: PultRefusal | None
    rearm: RearmRefusal | None             # «✍️ Вернуть запись гостю»
    rearm_tg: bool                         # кнопка вернёт гостю и бот
    unpair: UnpairRefusal | None
    drop_wait: DropRefusal | None          # «🗑 Не ждать»; ожидания нет — `None` и в `Journal.wait` пусто
    record_back: RecordRefusal | None      # «↩️ Вернуть запись»
    record: Host
    target: Addr4 | None
    record_manual: bool
    quorum: Seen | None                    # счёт голосов — когда сервер лишён кворума или идёт ничья
    back_quorum: Seen | None               # сколько голосующих видят бот на втором сервере; `None` — не известно
    down_since: Moment | None
    journal: bool                          # переезд шёл журналом
    reading_since: Moment | None           # с какого момента гостевой экземпляр не пишет: уступил эпоху основе


# ── reserve.summary: строка резерва на главной администратора ────────────────
SummaryDot = Literal["ready", "wait", "down"]
SummaryVariant = Literal["leaving", "away", "returning", "relay_home", "hosting", "relay_guest", "down", "offline",
                         "never", "not_ready", "ready"]


@dataclass(frozen=True)
class MainLine:
    """Пара одной строкой: вариант, момент (с какого или до какого — по варианту), причина неготовности."""
    peer: PeerName
    dot: SummaryDot
    variant: SummaryVariant
    at: Moment | None = None
    why: Direction | None = None           # к `not_ready`


# ── гостевой экземпляр ───────────────────────────────────────────────────────
@dataclass(frozen=True)
class Reading:
    """Гостевой экземпляр не пишет решений: уступил эпоху основе (основа взяла её после него и снова пропала) — под
    какой эпохой и с какого момента; право записи ему возвращает «✍️ Вернуть запись гостю» (`reserve.rearm`)."""
    epoch: Epoch
    at: Moment | None


@dataclass(frozen=True)
class Guest:
    """Гостевой экземпляр на этом сервере глазами бота резерва."""
    running: bool
    reading: Reading | None
    online: Count                          # устройств основы на связи у гостя


# что резерв знает о сервере основы: alive — на связи; suspect — молчит,
# ещё не «недоступен»; dead — недоступен
PrimarySeen = Literal["alive", "suspect", "dead"]


@dataclass(frozen=True)
class Hosted:
    """Гостевой экземпляр о себе: какой сервер его несёт и с какого момента, почему пользователи переехали, что
    резерв знает о сервере основы, рычаг возврата, устройств на связи, голоса о боте здесь, запись основы."""
    reserve: PeerName
    own: PeerName
    since: Moment | None
    reason: MoveKind | None
    primary: PrimarySeen | None
    primary_since: Moment | None
    return_immediate: bool | None
    online: Count
    votes: Seen | None
    threshold: Count
    waiting_members: bool
    record: Host
    can_return: bool
    reading: Reading | None


@dataclass(frozen=True)
class Summary:
    main: MainLine | None                  # `None` — пары нет (и у гостевого экземпляра)
    hosted: Hosted | None                  # гостевой экземпляр о себе; у сервера — `None`


__all__ = ["Can", "Guest", "Hosted", "Inbound", "Keep", "KeepKind", "MainLine", "Move", "MoveStep", "OpenBy",
           "OutState", "Outbound", "PrimarySeen", "Pult", "Reading", "Summary", "SummaryDot",
           "SummaryVariant"]
