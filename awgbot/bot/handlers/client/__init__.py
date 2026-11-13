"""
handlers/client/ — роутер пользователя (и активация инвайта).
Части: main — роутер, /start и активация (в том числе кодом друга и кодом у
действующего профиля); menu — «💳 Подписка», «📱 Устройства» и карточка
устройства прежним слоем для реестра экранов вне события и для частей, ещё не
переведённых на агента; home — главная, «💳 Подписка», помощь, отсрочка и вход
в паузу над клиентом агента; devices — «📱 Устройства», выдача, карточка
устройства и её действия (имя, лимит, передача другу) над клиентом агента;
adding — добавление устройства (себе и другу) над клиентом агента; add —
удаление устройства; pause — ручная блокировка своего устройства, постановка и
снятие паузы подписки. Роутер один (в main), части регистрируют на нём и
импортируются в порядке прежнего модуля; фильтры перенесённых между частями
обработчиков не пересекаются, а обработчики ввода — после команд main.

Тонкие обработчики: приняли → проверили владение → позвали агента (или services
на прежнем слое) → отрисовали. Статус сервера в приветствии — из отметки
монитора (ни одного exec на /start).

Ввод текста — на месте экрана (ask_here) с инлайн «✖️ Отмена»; после ввода
бот рисует экран-контекст заново с итогом первой строкой (back_to_context).
Числа — пресетами (PresetCB), «✏️ Другое» — ввод.
"""
from __future__ import annotations

from .main import (
    router, ADD_FROM_DEVICES, _bot_username, main_payload, _show_main, start_activation, start_cold,
    code_activation, _try_activate, _activate_friend, _notify_owner_activated, take_code_as_member,
    parse_link, start_client_with_code, open_list_link, code_client, start_client)
from .menu import sub_parts, devices_payload, device_card_parts
from .home import (
    show_main, menu_main, menu_info, help_root, help_skip, grace_take, show_sub, pause_ask, pause_other,
    user_pause_guard, pause_cancel)
from .devices import (
    menu_devices, _issuable, menu_gen_pick, _issue, device_open, client_device_edit_name_start,
    client_device_edit_name_apply, device_connect_menu, client_edit_device_traffic,
    _apply_device_limit, device_limit_preset, client_edit_traffic_apply, device_transfer_ask,
    device_transfer_do, device_reinvite, device_gen, _send_invite)
from .adding import (
    device_add_start, device_add_for_whom, device_add_for_whom_stale, device_add_name, _limit_note,
    _create_own, _create_for_friend, device_add_limit_preset, device_add_traffic)
from .add import _show_delete_prompt, device_delete_ask, device_delete_confirm
from .pause import (
    _blockable, client_block_ask, client_block_device, client_unblock_device, _enter_pause, pause_pick,
    pause_other_apply, pause_resume)

__all__ = ["router", "ADD_FROM_DEVICES", "_bot_username", "main_payload", "_show_main", "start_activation",
    "start_cold", "code_activation", "_try_activate", "_activate_friend", "_notify_owner_activated",
    "take_code_as_member", "parse_link", "start_client_with_code", "open_list_link", "code_client", "start_client",
    "sub_parts", "devices_payload", "device_card_parts", "show_main", "menu_main", "menu_info", "help_root",
    "help_skip", "grace_take", "show_sub", "pause_ask", "pause_other", "user_pause_guard", "pause_cancel",
    "menu_devices", "_issuable", "menu_gen_pick", "_issue", "device_open",
    "client_device_edit_name_start", "client_device_edit_name_apply", "device_connect_menu",
    "client_edit_device_traffic", "_apply_device_limit", "device_limit_preset",
    "client_edit_traffic_apply", "device_transfer_ask", "_send_invite", "device_transfer_do",
    "device_reinvite", "device_gen", "device_add_start", "device_add_for_whom",
    "device_add_for_whom_stale", "device_add_name", "_limit_note", "_create_own",
    "_create_for_friend", "device_add_limit_preset", "device_add_traffic", "_show_delete_prompt",
    "device_delete_ask", "device_delete_confirm", "_blockable", "client_block_ask", "client_block_device",
    "client_unblock_device", "_enter_pause", "pause_pick", "pause_other_apply", "pause_resume"]
