"""friends.py — часть пакета client (см. __init__): приглашение другу, переданные устройства, пояснения к выдаче."""

from __future__ import annotations

from ..fmt import _e, client_link, owner_link, holder_link, _n_devices, profile_link
from .activation import ACTIVATION_OK
from awgbot.render import device as _device, profile as _profile


# ── приглашение другу ────────────────────────────────────────────────────────

def _invite_link(code: str, bot_username: str) -> str:
    return f"https://t.me/{bot_username}?start={code}"


def friend_invite_message(device_name: str, code: str, bot_username: str) -> str:
    """Сообщение для пересылки: ссылка и команда, «в боте» — ссылкой на бота."""
    bot = f'<a href="https://t.me/{bot_username}">в боте</a>' if bot_username else "в боте"
    return (f"Твоё приглашение для устройства «{_e(device_name)}» 👇\n"
            f"{_invite_link(code, bot_username)}\n"
            f"или {bot}: <code>/code {code}</code>")


def friend_invite_plain(device_name: str, code: str, bot_username: str) -> str:
    """То же без разметки — для кнопок «📋 Скопировать» и «📤 Отправить».
    Текст копирования — не длиннее 256 знаков (лимит Telegram), поэтому имя
    устройства режется, а не код в конце."""
    name = device_name if len(device_name) <= 40 else device_name[:39] + "…"
    return (f"Твоё приглашение для устройства «{name}»: "
            f"{_invite_link(code, bot_username)} "
            f"или в Telegram-боте @{bot_username}: /code {code}")


def finish_friend_invite(device_name: str) -> str:
    return f"☝️ Отправь приглашение другу — он активирует и получит устройство «{_e(device_name)}»"


# ─────────────────────────────────────────────────────────────────────────────
# Уведомления о переданных устройствах (как были)
# ─────────────────────────────────────────────────────────────────────────────

def lent_device_deleted_by_holder_notice(dev, used: int, limit: int) -> str:
    """Владельцу: держатель удалил переданное устройство; второй строкой —
    сколько ещё можно добавить (без лимита или без места — строки нет)."""
    return _device.lent_device_deleted_by_holder_notice(holder_link(dev), dev.name, used, limit)


def lent_device_deleted_by_admin_notice(dev) -> str:
    return _device.lent_device_deleted_by_admin_notice(dev.name)


lent_device_reassigned_notice = _device.lent_device_reassigned_notice


def lent_device_deleted_by_owner_notice(dev) -> str:
    return _device.lent_device_deleted_by_owner_notice(owner_link(dev), dev.name)


_names_list = _profile.names_list


def friend_device_added(dev, donor, n_held: int, *, guest: bool = False) -> str:
    """«✅ Устройство «X» от профиля [Петя] добавлено»; гостю с несколькими —
    второй строкой счёт (у пользователя его говорит главная, которая идёт следом)."""
    head = f"✅ Устройство «{_e(dev.name)}» от профиля {client_link(donor)} добавлено"
    if guest and n_held > 1:
        return head + f".\nТеперь у тебя {_n_devices(n_held)}"
    return head


def friend_other_donor_refusal(held: list, donor) -> str:
    """Отказ по правилу одного дарителя: что и почему, затем шаг."""
    names = [d.name for d in held]
    one = len(names) == 1
    link = client_link(donor)
    return (f"⛔ Это приглашение от другого профиля, а у тебя уже есть "
            f"{'устройство' if one else 'устройства'} {_names_list(names)} от профиля {link}. "
            "Устройства можно получать только от одного профиля.\n"
            f"Хочешь принять новое — удали {'устройство' if one else 'все устройства'} "
            f"от профиля {link} и открой приглашение ещё раз")


def guest_upgraded(donor, moved: list, limit: int) -> str:
    if len(moved) == 1:
        intro = (f"Переданное тебе устройство от профиля {client_link(donor)} "
                 "перенесено в твой профиль — перенастраивать ничего не нужно, оно работает как раньше:")
    else:
        intro = (f"Переданные тебе устройства от профиля {client_link(donor)} "
                 "перенесены в твой профиль — перенастраивать ничего не нужно, они работают как раньше:")
    lines = [ACTIVATION_OK, "", intro]
    lines += [f"• {_e(d.name)}" for d in moved]
    if limit and len(moved) > limit:
        lines += ["", f"В твою подписку входит {_n_devices(limit)}, а перенесено {len(moved)} — "
                      f"работают все. Чтобы добавить новое, удали {len(moved) - limit + 1}"]
    return "\n".join(lines)


def guest_upgraded_donor_notice(moved: list, holder, used: int, limit: int) -> str:
    """Дарителю: гость стал пользователем, переданное ушло к нему (слова — render/profile)."""
    return _profile.guest_upgraded_donor_notice([d.name for d in moved], client_link(holder), used, limit)


def guest_upgraded_admin_tail(donor, moved: list, limit: int, bot_username: str = "") -> str:
    """Хвост уведомления админу: «(от профиля [Вася])» — ссылкой на карточку."""
    return _profile.guest_upgraded_admin_tail(profile_link(donor, bot_username), len(moved), limit)


FRIEND_ALREADY_USER = (
    "Ты администратор — принимать чужие устройства незачем: все устройства "
    "сервера и так под твоим управлением 🙂"
)


def friend_activated(device_name: str) -> str:
    """Первый экран гостя после активации — сразу выбор платформы, как у пользователя."""
    return f"🎉 Тебе передали устройство «{_e(device_name)}». Где будешь его настраивать?"


friend_activated_host_notice = _device.friend_activated_host_notice


# ── пояснения к выдаче (в одном сообщении с содержимым) ──────────────────────

def finish_link(name: str) -> str:
    return (f"☝️ Ссылка для устройства «{_e(name)}» — нажми на неё, чтобы скопировать, "
            "и вставь в AmneziaVPN")


def finish_qr(name: str) -> str:
    return (f"🔳 QR для устройства «{_e(name)}» — в AmneziaVPN «＋» → «Создать из QR-кода» "
            "и наведи камеру на этот код")


def finish_file(name: str) -> str:
    return f"📄 Файл для устройства «{_e(name)}» — открой его в AmneziaVPN"
