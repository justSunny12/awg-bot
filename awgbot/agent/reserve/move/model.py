"""model.py — виды экранов хода переезда, возврата и гостевого экземпляра в разделе «🛟 Резерв».

Как и виды карточки (`reserve.model`), — как есть: ровно те поля, что читают тексты и клавиатуры
диалогов «🔀 Переезд», «↩️ Вернуть пользователей», «⚠️ Вернуть без …», «↩️ Вернуть всё на …»,
живого сообщения хода, экрана «не ждать», «✍️ Вернуть запись гостю» и карточки резерва у
гостевого экземпляра, под прежними именами словарей экранов; значения — из тех же тел резерва.
Причины отказа — словами тел (`why`): кодами они заговорят, когда состояние пары перейдёт к
автоматам резерва.

Свой адрес сервера, который диалоги возврата называют («запись вернётся на …»), в виды не входит:
его резолв тело запоминает в состоянии записи — чтение экрана его не берёт, экран — прежним путём.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.reserve.model import Host, Iso, Name, Why, Word
from awgbot.proto.types import Min

# Отказ действия словами тела: прежние обработчики показывали текст отказа как есть (всплывашкой);
# `REFUSED_MARKED` — текст уже размечен тем, кто отказал (разметку всплывашка снимает).
REFUSED: Final = "refused"
REFUSED_MARKED: Final = "refused_html"
# «✍️ Вернуть запись гостю»: условия устарели, пока диалог висел (кнопку сняли); локального канала к
# гостевому экземпляру нет или он не ответил «пишу» — факт «только читает» возвращён
STALE: Final = "stale"
NO_LINK: Final = "no_link"
RearmWhy = Literal["stale", "no_link"]

Count = Annotated[int, Min(0)]


@dataclass(frozen=True)
class Seen:
    """Сколько голосующих видят сервер (`y`) из скольких (`v`)."""
    y: Count
    v: Count


@dataclass(frozen=True)
class MoveAsk:
    """«🔀 Переезд на …»: почему нельзя (пусто — можно); можно — второй сервер, запись, куда она
    переключится, меняет ли её человек, счёт голосов, если сервер лишён кворума или идёт ничья."""
    why: Why
    name: Name = ""
    record: Host = ""
    target: Host = ""
    manual: bool = False
    quorum: Seen | None = None


@dataclass(frozen=True)
class MoveLive:
    """Живое сообщение хода переезда: состояние и шаг, моменты пакета, запись и куда она идёт,
    причина срыва, устройств на связи здесь и там."""
    name: Name
    state: Word
    step: Word
    pkg_at: Iso
    record: Host
    target: Host
    manual: bool
    reason: Why
    online: Count
    there: Count


@dataclass(frozen=True)
class ReturnAsk:
    """«↩️ Вернуть пользователей» у основы: почему нельзя (пусто — можно); второй сервер, запись,
    меняет ли её человек."""
    why: Why
    name: Name = ""
    record: Host = ""
    manual: bool = False


@dataclass(frozen=True)
class ForceAsk:
    """«⚠️ Вернуть без …»: почему нельзя (пусто — можно); второй сервер, с какого момента он не на
    связи, запись, меняет ли её человек, идёт ли журнал, сколько голосующих видят бот на нём
    (`None` — голоса не известны)."""
    why: Why
    name: Name = ""
    since: Iso = ""
    record: Host = ""
    manual: bool = False
    jrn: bool = False
    quorum: Seen | None = None


@dataclass(frozen=True)
class Delivery:
    """Что сервис доставки сообщений бота говорит о получателе (вебхук не снимается): стоит ли
    адрес приёма, сколько сообщений в очереди, момент последней ошибки доставки (секунды эпохи;
    0 — ошибки нет). Сам адрес не нужен — по нему решают только «стоит или нет»."""
    addressed: bool
    pending: Count
    error_at: Count = 0


@dataclass(frozen=True)
class EvictAsk:
    """«↩️ Вернуть всё на …» у резерва: почему нельзя (пусто — можно), второй сервер."""
    why: Why
    name: Name


@dataclass(frozen=True)
class C9Mark:
    """Отметка ожидания правок бота на резерве: с какого момента жду, на связи ли он, с какого
    момента недоступен, сколько перенесено, почему снять нельзя (пусто — можно)."""
    since: Iso
    online: bool
    down_since: Iso
    moved: Count
    drop_why: Why


@dataclass(frozen=True)
class C9Screen:
    """Экран «не ждать»: отметка (`None` — её уже нет) и имя второго сервера."""
    mark: C9Mark | None
    name: Name


@dataclass(frozen=True)
class RearmAsk:
    """«✍️ Вернуть запись гостю»: условия ещё в силе; второй сервер, с какого момента гость только
    читает, вернёт ли кнопка гостю и бот (основа его забирала)."""
    ok: bool
    name: Name = ""
    at: Iso = ""
    tg: bool = False


@dataclass(frozen=True)
class Rearmed:
    """Запись гостю возвращена: сколько его правок заменены более поздними решениями второго
    сервера и как второй сервер записан у пары (пусто — имени нет)."""
    superseded: Count
    name: Name


@dataclass(frozen=True)
class GuestPrimary:
    """Сервер основы глазами резерва: `alive`, `rf`, `dead` или пусто; с какого момента."""
    status: Word
    since: Iso


@dataclass(frozen=True)
class GuestQuorum:
    """Голоса о боте здесь (гость — лидер): видят `y` из `v`, порог `t`."""
    y: Count
    v: Count
    t: Count


@dataclass(frozen=True)
class GuestCard:
    """Карточка «🛟 Резерв» у гостевого экземпляра и корень его «⚙️ Настроек»: резерв и с какого
    момента он несёт нагрузку, сервер основы, устройств на связи здесь, голоса, ждёт ли гость
    состав голосующих, запись основы и можно ли вернуть пользователей кнопкой."""
    name: Name
    since: Iso
    own_name: Name
    primary: GuestPrimary
    online: Count
    quorum: GuestQuorum | None
    quorum_phase: Word
    record: Host
    can_return: bool


__all__ = ["NO_LINK", "REFUSED", "REFUSED_MARKED", "STALE", "C9Mark", "C9Screen", "Delivery", "EvictAsk",
           "ForceAsk", "GuestCard", "GuestPrimary", "GuestQuorum", "MoveAsk", "MoveLive", "RearmAsk", "RearmWhy",
           "Rearmed", "ReturnAsk", "Seen"]
