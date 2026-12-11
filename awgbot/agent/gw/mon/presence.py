"""presence.py — «свой канал к администратору»: два положения шлюза.

- своего канала нет — адаптер включён, а привязки администратора с отметкой этого бота нет (администратор ещё не
  нажал /start в нынешнем боте), или адаптер выключен (бот шлюза не работает): события ждут в очереди, серверу
  едет их число (`attn`), письмо — по общим правилам;
- адаптер включён и отметка есть — свой канал: поля `attn` нет.

Отметку «диалог открыт» ставит только то, что доказывает диалог (бот — `identity.seen`); смена бота и смена
привязок сами дают несовпадение: отметка прежнего бота нынешнему не подходит. Бот ещё не назвал себя (номера нет) —
диалога с ним не доказать. Всё — без сети: адаптер и участник из базы.
"""
from __future__ import annotations

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.channels.telegram.model import Adapter
from awgbot.agent.identity import api as identity_api


def dialog_open(adapter: Adapter, identity: identity_api.Api) -> bool:
    if not adapter.on or not adapter.number:
        return False
    admin = identity.admin()
    if admin is None:
        return False
    mark = f"telegram:{adapter.number}"
    return any(b.seen_by == mark for b in admin.bindings)


def own(telegram: telegram_api.Api, identity: identity_api.Api) -> bool:
    """Свой канал есть: адаптер включён и администратор открыл диалог с нынешним ботом."""
    return dialog_open(telegram.adapter(), identity)


__all__ = ["dialog_open", "own"]
