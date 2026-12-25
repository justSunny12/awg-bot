"""Кнопки главной администратора: ряды блоков и слова-кнопки у своих строк."""
from __future__ import annotations

from awgbot.bot import ui
from awgbot.bot.callbacks import AdminSelfCB, BroadcastCB, ClientCB, DeviceCB, GwSlotCB, Menu, RoutingCB, SetCB, UpdateCB
from awgbot.bot.keyboards import issue
from awgbot.bot.keyboards.devices.terms import FROM_MAIN as ADD_DEVICE
from awgbot.bot.keyboards.profiles.extend import FROM_MAIN
from awgbot.bot.keyboards.profiles.roster import NEW
from awgbot.render.devices import terms as device_terms
from awgbot.render.panel import admin as words


def rf_row() -> str:
    return ui.row((words.WHO_HAS_RF, SetCB(sec="rt_users")), (words.RF_PARAMS, SetCB(sec="rt_params")))


def switch(slot: int) -> str:
    """«переключить» — вопрос о переводе трафика на живой резерв."""
    return ui.word(words.SWITCH, GwSlotCB(action="switch_ask", slot=slot, val="l"))


def profiles_row() -> str:
    return ui.row((words.ALL_PROFILES, Menu(action="clients")), (words.ADD_PROFILE, Menu(action=NEW)),
                  (words.BROADCAST, BroadcastCB(action="pick")))


def extend(profile: int) -> str:
    """«продлить» с главной: «Отмена» и итог — на ней же."""
    return ui.word(words.EXTEND, ClientCB(action=FROM_MAIN, client_id=profile))


def issue_words(device: int) -> list[str]:
    """«ссылка», «QR», «файл» — выдача одного своего устройства."""
    return [ui.word(label, DeviceCB(action=action, device_id=device))
            for label, action in zip((words.LINK, words.QR, words.FILE), issue.ACTIONS)]


def mine_row(*, more: bool, rf_profile: int | None) -> str:
    """`more` — на виду не все; `rf_profile` — чей доступ через шлюзы открыть (`None` — он не виден)."""
    return ui.row((words.ALL_DEVICES, Menu(action="devices")) if more else None,
                  (device_terms.ADD, AdminSelfCB(action=ADD_DEVICE)),
                  None if rf_profile is None else (words.MY_RF, RoutingCB(action="panel", ref=rf_profile)))


def update(tag: str) -> str:
    return ui.word(words.UPDATE, UpdateCB(action="install", tag=tag))


__all__ = ["extend", "issue_words", "mine_row", "profiles_row", "rf_row", "switch", "update"]
