"""Прежний путь части `base` — те же объекты, что `awgbot/render/textfmt/base.py`, не копии;
здесь же — три помощника, которым `render` не годится: ссылка на профиль читает номер
администратора из настроек установки, строка доступа и значок устройства — маски
блокировок и состояние подписки агента. Уйдёт вместе с `util/`."""

from __future__ import annotations

from awgbot.render.textfmt.base import (  # noqa: F401  — прежние имена
    MONTHS_RU, NBSP_THIN, Markup, _ADDR4, _BYTES_PER_GB, _BYTES_PER_TB, _SUB, _days, _days_word, _e, _limit_devices_str,
    _n_devices, _num, _updown, addr_codes, admin_device_link, amount, client_link, deep_link, details, frac2, gb,
    holder_link, holder_name, month_name, more, num, owner_link, owner_name, plain_ip, plural_ru, refreshed_link,
    rf_value, sub_line, tg_link, tree, unit_for, unlimited, updown_brief, used_of_limit, volume)
from awgbot.util import handshake


def profile_link(client, bot_username: str) -> str:
    """Имя профиля — ссылка на его карточку у админа (/start cl-<id>); у
    профиля самого админа карточки нет — простым текстом. Профиль из ответа агента
    (и вид над ним) аккаунта не несёт — профиль администратора он отмечает сам (`admin`)."""
    from awgbot.common import config
    if client is None:
        return "?"
    if getattr(client, "admin", False) is True or getattr(client, "tg_id", 0) == config.ADMIN_ID:
        return _e(client.name)
    return deep_link(bot_username, f"cl-{int(client.id)}", client.name)


def access_status_line(client) -> str:
    """Строка состояния доступа над строкой подписки — у админа в карточке
    профиля, у пользователя на главной и в «💳 Подписка». Только когда доступа
    нет, со значком по причине (система значков): исчерпанный лимит трафика
    (после доп. квоты) — ⛔, пауза — ⏸️, истёкшая подписка — 🔴; каждая
    строка говорит, почему не работает. Ручная блокировка — не здесь."""
    from awgbot.agent import blocks
    from awgbot.agent.enums import SubStatus
    mask = int(getattr(client, "block_reason", 0) or 0)
    if mask & int(blocks.ClientBlock.TRAFFIC_CLIENT):
        return "⛔ Лимит трафика за месяц исчерпан — доступ приостановлен"
    if mask & int(blocks.ClientBlock.PAUSED):
        return "⏸️ Подписка на паузе — доступ приостановлен"
    if getattr(client, "status", None) != SubStatus.ACTIVE:
        return "🔴 Подписка истекла — доступ приостановлен"
    return ""


# ─────────────────────────────────────────────────────────────────────────────
# Устройства
# ─────────────────────────────────────────────────────────────────────────────

def device_state(dev, *, for_admin: bool = False) -> str:
    """Один значок состояния устройства, по приоритету: ⛔ заблокировано
    (видимой для роли причиной) → ⏸️ только пауза профиля (каскад PAUSED —
    не блокировка) → ⏳ приглашение другу не принято → 🟢 онлайн
    → 🔴 офлайн (решение 15.10.2026: кружок онлайна — зелёный/красный, как
    везде; ⚪ не используется). Для строк списков и кнопок."""
    from awgbot.agent import blocks
    if getattr(dev, "is_gateway", 0):
        return "🛰"
    mask = int(getattr(dev, "block_reason", 0))
    if blocks.blocked_marker_device(mask & ~int(blocks.DeviceBlock.PAUSED), for_admin=for_admin):
        return "⛔"
    if blocks.blocked_marker_device(mask, for_admin=for_admin):
        return "⏸️"
    friend = getattr(dev, "friend", None)
    if friend is not None and getattr(friend, "status", None) == "pending":
        return "⏳"
    return "🟢" if device_online(dev) else "🔴"


def device_online(dev) -> bool:
    """На связи ли устройство — полем чтения агента (`online` вида устройства): правило и порог —
    у модуля трафика, здесь ответ только показывается. У записи прежнего слоя (устройство прямо из
    базы) такого поля нет — для неё, пока её экраны не переехали к агенту, правило прежнего слоя."""
    got = getattr(dev, "online", None)
    if got is None:
        return handshake.is_online(getattr(dev, "last_handshake", None))
    return bool(got)
