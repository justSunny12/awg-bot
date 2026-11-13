"""
handlers/admin/clients/ — профили глазами администратора.
Части: card — роутер и прежние сборки списка, карточки и «✏️ Изменить» (реестру экранов вне события);
cards — список и карточка над клиентом агента; views — экраны профиля над клиентом агента: «✏️ Изменить»,
приглашения к имени, лимитам и периоду, тумблер «уведомить», продление и снятие паузы (экраны), новое
приглашение, вопрос об удалении; notify — состояние тумблера и правило «говорить ли пользователю»;
wizard — шаги нового профиля до срока; create — срок нового профиля и приглашение; edit — запись имени,
лимитов и периода; delete — удаление; extend — прежняя сборка экрана продления (реестру вне события);
renew — продление и снятие паузы (запись). Роутер один (в card), части регистрируют на нём и
импортируются в порядке прежнего модуля; cards и views — сразу за card: их фильтры с прочими не
пересекаются, а тумблер остатка (views) обязан стоять раньше выбора срока продления (renew — последним).

Список, карточка, подменю «✏️ Изменить», создание пресетами с приглашением,
имя / лимиты / период с итогом первой строкой, продление с тумблером остатка,
удаление, новое приглашение, снятие паузы. Ввод текста — на месте экрана
(ask_here), возврат — в экран-контекст (back_to_context).
"""
from __future__ import annotations

from .card import router, clients_screen, client_card_parts, client_edit_parts, _show_client_card, client_open
from .cards import clients_list, profile_open
from .views import (
    client_edit, edit_name_start, edit_limit_start, edit_client_traffic_start, edit_period_start,
    notify_toggle, extend_start, extend_keep_toggle, admin_resume_pause, regen_invite, client_delete_confirm)
from .notify import notify_on, reset_notify
from .wizard import (
    add_client_start, add_client_name, add_client_devs_preset, _devs_chosen, add_client_limit,
    add_client_traffic_preset, _traffic_chosen, add_client_traffic)
from .create import add_client_period, _invite_menu
from .edit import (
    _client_or_alert, edit_name_apply, _apply_devs_limit,
    edit_limit_preset, edit_limit_apply, _apply_traffic_limit,
    edit_traffic_preset, edit_traffic_apply, edit_period_start_apply,
    edit_period_end_apply, edit_period_button)
from .delete import client_delete_apply
from .extend import extend_screen
from .renew import extend_period_chosen, _do_extend, admin_resume_pause_yes

__all__ = ["router", "clients_screen", "clients_list", "client_card_parts", "client_edit_parts",
    "_show_client_card", "client_open", "profile_open", "client_edit", "add_client_start", "add_client_name",
    "add_client_devs_preset", "_devs_chosen", "add_client_limit", "add_client_traffic_preset",
    "_traffic_chosen", "add_client_traffic", "add_client_period", "_invite_menu",
    "_client_or_alert", "edit_name_start", "edit_name_apply", "edit_limit_start",
    "_apply_devs_limit", "edit_limit_preset", "edit_limit_apply", "edit_client_traffic_start",
    "_apply_traffic_limit", "edit_traffic_preset", "edit_traffic_apply", "edit_period_start",
    "edit_period_start_apply", "edit_period_end_apply", "edit_period_button", "regen_invite",
    "client_delete_confirm", "client_delete_apply", "extend_screen", "extend_start", "extend_keep_toggle",
    "extend_period_chosen", "_do_extend", "admin_resume_pause", "admin_resume_pause_yes",
    "notify_toggle", "notify_on", "reset_notify"]
