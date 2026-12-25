"""Кнопки карточки профиля в её тексте: слово-правка у своей строки, дверь к прочим устройствам и ряды под
таблицами — «➕ Устройство», «✏️ Имя», новое приглашение ждущему, блокировка и удаление."""
from __future__ import annotations

from awgbot.bot import ui
from awgbot.bot.callbacks import BlockCB, ClientCB, RoutingCB
from awgbot.bot.keyboards.profiles.terms import TARGET, add_device
from awgbot.render import blocks as block_words
from awgbot.render.profiles import card as words
from awgbot.render.profiles import terms


def _to(action: str, profile: int) -> ClientCB:
    return ClientCB(action=action, client_id=profile)


def verbs(profile: int, *, forever: bool, lift: bool, rf: bool) -> words.Verbs:
    """`forever` — продлевать нечего, `lift` — паузу можно снять, `rf` — доступ через шлюзы профилю виден."""
    return words.Verbs(extend="" if forever else ui.word(terms.EXTEND, _to("extend", profile)),
                       period=ui.word(words.CHANGE, _to("edit_period", profile)),
                       lift=ui.word(words.LIFT, _to("resume_pause", profile)) if lift else "",
                       seats=ui.word(terms.LIMIT, _to("edit_limit", profile)),
                       traffic=ui.word(terms.LIMIT, _to("edit_traffic", profile)),
                       rf=ui.word(words.RF_SET, RoutingCB(action="panel", ref=profile)) if rf else "")


def rest(profile: int, n: int) -> str:
    """Дверь в «Устройства» профиля: столько на карточку не вошло."""
    return ui.word(words.more(n), _to("devices", profile))


def actions(profile: int, *, reinvite: bool, blocked: bool) -> str:
    """`reinvite` — приглашение не принято, `blocked` — есть ручные причины."""
    block = ((block_words.UNBLOCK, BlockCB(target=TARGET, action="menu_unblock", ref=profile)) if blocked
             else (block_words.BLOCK, BlockCB(target=TARGET, action="menu_block", ref=profile)))
    return (ui.row(add_device(profile),
                   (words.NAME, _to("edit_name", profile)),
                   (words.REINVITE, _to("regen_invite", profile)) if reinvite else None)
            + ui.row(block, (words.DELETE, _to("delete", profile), "danger")))


__all__ = ["actions", "rest", "verbs"]
