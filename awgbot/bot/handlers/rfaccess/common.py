"""common.py — помощники раздела «РФ-доступ»: чей профиль на экране, видим ли раздел, отказы словами роли, путь и панель, чтения
пачкой.

Профиль — у администратора из кнопки (без номера — свой), у пользователя — свой из ответа входа, у гостя — профиль,
которым он держит переданные устройства: номер в кнопке бывает из чужого или прежнего сообщения. Видим ли доступ
через шлюзы — решение агента (`routing.subject(...).state`: `off` — доступа нет), бот его не повторяет и проверяет на
каждом нажатии: разрешение могли отозвать, пока экран висел.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Final

from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from awgbot.agent.access.model import OWNER, Who
from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import GATEWAY, NO_DEVICE, NOT_ALLOWED, Subject
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import errors, reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import ClientCB, RoutingCB
from awgbot.bot.keyboards import bar
from awgbot.bot.middleware import ADMIN, INVITED
from awgbot.bot.place import Place
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.panel.client import RF_NAME
from awgbot.render.rfaccess.terms import NOT_ALLOWED_ADMIN, UNAVAILABLE
from awgbot.render.textfmt.atoms import Toast, toast_cap
from awgbot.render.textfmt.fit import Step

PANEL: Final = "rf"                               # вид панели в реестре (ссылка `/start rf`, возврат, «✖️ Отмена»)
SITES: Final = "sites"                            # вид списка своих сайтов в реестре
GONE: Final = {NO_PROFILE: Toast.no_profile}      # профиля нет — нажатию всплывашка


# (связь, кто, слово роли, профиль, место показа) → экран раздела; раздел профилю не виден — `None`
Build = Callable[[Link, Who, str, int, Place | None], Awaitable[screens.Parts | None]]


def routing(link: Link) -> Any:
    return link.of(routing_api.Api, "routing")


def profile_of(who: Who, role: str, ref: int = 0) -> int | None:
    """Профиль экрана; `None` — его нет (гость без переданных, участник без профиля)."""
    if role == ADMIN and ref:
        return int(ref)
    own = who.holder if role == INVITED else who.profile
    return None if own is None else int(own)


def foreign(who: Who, role: str, profile: int) -> bool:
    """Администратор открыл чужой профиль: путь — через его карточку, переподключается владелец."""
    return role == ADMIN and profile != who.profile


def visible(subject: Subject) -> bool:
    return subject.state != "off"


def closed_words(role: str) -> str:
    """Почему раздела нет: администратору — причина и шаг, прочим — без причины."""
    return NOT_ALLOWED_ADMIN if role == ADMIN else UNAVAILABLE


async def closed(cb: CallbackQuery, role: str) -> None:
    await cb.answer(toast_cap(closed_words(role)), show_alert=True)


def words(role: str) -> dict[str, str]:
    """Отказы операций раздела словами: не разрешено и устройства нет — как закрытый раздел; устройство в слоте шлюза
    (кнопка из прежнего сообщения) — так же."""
    return {**GONE, NOT_ALLOWED: closed_words(role), NO_DEVICE: closed_words(role), GATEWAY: closed_words(role)}


async def refused(event: CallbackQuery | Message, e: BaseException, role: str) -> str:
    """Отказ словами роли; чужое устройство (`denied{owner}`) — как закрытый раздел, без причины. Прочее — входу."""
    if isinstance(e, RemoteError) and e.name == "denied" and e.data.get("why") == OWNER:
        return await errors.tell(event, closed_words(role))
    return await errors.refused(event, e, words(role))


@dataclass(frozen=True)
class Seen:
    """Раздел профиля: доступ, свои сайты, имя чужого профиля (свой — пусто) — его несёт путь."""
    subject: Subject
    domains: list[str]
    name: str
    more: list[Any]                 # чтения вызывающего


async def seen(link: Link, who: Who, role: str, profile: int, *more: Any) -> Seen:
    """Одной пачкой; профиля нет — отказ `no_profile` наружу."""
    calls = [routing(link).subject.call(profile), routing(link).domains.call(profile), *more]
    stranger = foreign(who, role, profile)
    if stranger:
        calls.append(link.of(users_api.Api, "users").get.call(profile))
    got = reads.batch_ok(await link.batch(*calls), NO_PROFILE)
    return Seen(got[0], [str(d) for d in got[1]], str(got[-1].name) if stranger else "", got[2:2 + len(more)])


def steps(role: str, profile: int, name: str) -> tuple[Step, ...]:
    """Путь до панели вместе с ней; чужой профиль (`name`) — через его карточку."""
    above = (*bar.steps(role, "profiles"), Step(name, ClientCB(action="open", client_id=profile).pack(), subject=True)) if name \
        else bar.steps(role)
    return *above, Step(RF_NAME, RoutingCB(action="panel", ref=profile).pack())


def under(role: str, name: str) -> InlineKeyboardMarkup:
    """Панель разделов под экраном; открытый раздел у администратора значит, что шлюзы есть."""
    got = bar.bar(role, "profiles" if name else "home", gateways=role == ADMIN, at_root=False)
    assert got is not None                                 # раздел — у трёх ролей с панелью
    return got


def screen_of(parts: Build) -> screens.Builder:
    """Сборщик реестра для экрана раздела: профиль — `ref` (у администратора; прочим — свой); профиля нет или раздел
    закрыт — экрана нет."""
    async def screen(ref: int, *, who: Who, link: Link, role: str, place: Place | None = None, **_: Any) -> screens.Parts | None:
        profile = profile_of(who, role, ref)
        if profile is None:
            return None
        try:
            return await parts(link, who, role, profile, place)
        except RemoteError as e:
            if errors.why(e) != NO_PROFILE:
                raise
            return None
    return screen


async def open_on(cb: CallbackQuery, callback_data: RoutingCB, state: FSMContext, who: Who, db: Db, link: Link, role: str,
                  parts: Build) -> None:
    """Экран раздела на месте нажатого; прежний диалог закрывается после чтений: отказ его не трогает."""
    profile = profile_of(who, role, callback_data.ref)
    if profile is None:
        await closed(cb, role)
        return
    try:
        shown = await parts(link, who, role, profile, show.origin(cb)[1])
    except RemoteError as e:
        await refused(cb, e, role)
        return
    if shown is None:
        await closed(cb, role)
        return
    await state.clear()
    await show.edit(cb, db, *shown)
    await cb.answer()


__all__ = ["Build", "GONE", "PANEL", "SITES", "Seen", "closed", "closed_words", "foreign", "open_on", "profile_of",
           "refused", "routing", "screen_of", "seen", "steps", "under", "visible", "words"]
