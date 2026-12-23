"""common.py — помощники раздела «РФ-доступ»: чей профиль на экране, видим ли раздел, отказы словами роли, выход.

Профиль — у администратора из кнопки (без номера — свой), у пользователя — свой из ответа входа, у гостя — профиль,
которым он держит переданные устройства: номер в кнопке бывает из чужого или прежнего сообщения. Видим ли доступ
через шлюзы — решение агента (`routing.subject(...).state`: `off` — доступа нет), бот его не повторяет и проверяет на
каждом нажатии: разрешение могли отозвать, пока экран висел.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram.types import CallbackQuery, Message

from awgbot.agent.access.model import OWNER, Who
from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import GATEWAY, NO_DEVICE, NOT_ALLOWED, Subject
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import errors, reads, ui
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import ClientCB, FriendCB, Menu
from awgbot.bot.middleware import ADMIN, INVITED
from awgbot.proto.errors import RemoteError
from awgbot.render.rfaccess.terms import NOT_ALLOWED_ADMIN, UNAVAILABLE
from awgbot.render.textfmt.atoms import Toast, toast_cap

PANEL: Final = "rf"                               # вид панели в реестре (ссылка `/start rf`, возврат, «✖️ Отмена»)
SITES: Final = "sites"                            # вид списка своих сайтов в реестре
GONE: Final = {NO_PROFILE: Toast.no_profile}      # профиля нет — нажатию всплывашка


def routing(link: Link) -> Any:
    return link.of(routing_api.Api, "routing")


def profile_of(who: Who, role: str, ref: int = 0) -> int | None:
    """Профиль экрана; `None` — его нет (гость без переданных, участник без профиля)."""
    if role == ADMIN and ref:
        return int(ref)
    own = who.holder if role == INVITED else who.profile
    return None if own is None else int(own)


def foreign(who: Who, role: str, profile: int) -> bool:
    """Администратор открыл чужой профиль: имя — в шапку, выход — в карточку, переподключается владелец."""
    return role == ADMIN and profile != who.profile


def scope(profile: int) -> str:
    """Область отметок экрана (`handlers/pick`): отметки другого профиля не считаются."""
    return f"rf:{int(profile)}"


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


async def subject_and_domains(link: Link, profile: int) -> tuple[Subject, list[str]]:
    got = reads.batch_ok(await link.batch(routing(link).subject.call(profile), routing(link).domains.call(profile)),
                         NO_PROFILE)
    return got[0], [str(d) for d in got[1]]


def back(who: Who, role: str, profile: int) -> ui.Button:
    """Выход панели: чужой профиль — «⬅️ Назад» в карточку, иначе «⬅️ В меню» своей главной."""
    if foreign(who, role, profile):
        return ui.back(ClientCB(action="open", client_id=profile))
    if role == INVITED:
        return ui.to_menu(FriendCB(action="refresh"))
    return ui.to_menu(Menu(action="main"))


__all__ = ["GONE", "PANEL", "SITES", "back", "closed", "closed_words", "foreign", "profile_of", "refused",
           "routing", "scope", "subject_and_domains", "visible", "words"]
