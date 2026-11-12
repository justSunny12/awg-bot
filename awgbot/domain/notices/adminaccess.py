"""adminaccess.py — тексты смены доступа администратора: ответ приславшему код и
уведомление остальным его аккаунтам.

Код администратора выпускает терминал сервера (`awg-bot admin code`), а
предъявляют его боту сообщением: аккаунт, приславший код, становится
администратором (первый), добавляется к нему (`--add`) или остаётся его
единственным аккаунтом Telegram (`--replace`).
"""
from __future__ import annotations

from awgbot.util.textfmt import _e

CODE_CMD = "<code>sudo awg-bot admin code</code>"


ALREADY = "ℹ️ Этот аккаунт уже администратор сервера — код ничего не изменил"


def claimed(variant: str) -> str:
    """Ответ аккаунту, чей код принят."""
    if variant == "replaced":
        return "✅ Этот аккаунт теперь единственный аккаунт администратора: прежние отвязаны. Открой меню: /start"
    if variant == "added":
        return "✅ Аккаунт добавлен администратору сервера. Открой меню: /start"
    return "✅ Этот аккаунт теперь администратор сервера. Открой меню: /start"


def refused(why: str, profile: str = "", limit: int = 0) -> str:
    """Ответ аккаунту, чей код не принят; `why` — причина отказа идентичности."""
    if why == "code_expired":
        return f"⛔ Срок кода вышел: он действует 10 минут. Новый код — на сервере: {CODE_CMD}"
    if why == "bound_elsewhere":
        whose = f"у профиля «{_e(profile)}»" if profile else "занят на этом сервере"
        return f"⛔ Этот аккаунт Telegram уже {whose} — пришли код с другого аккаунта"
    if why == "bindings_full":
        n = f"{int(limit)} " if limit else ""
        return (f"⛔ У администратора уже {n}аккаунта Telegram — больше не добавить. Оставить только этот: "
                "<code>sudo awg-bot admin code --replace</code>")
    if why == "admin_exists":
        return ("⛔ Администратор уже назначен — этот код ничего не меняет. Добавить аккаунт: "
                "<code>sudo awg-bot admin code --add</code>")
    if why == "no_admin":
        return f"⛔ Администратор ещё не назначен — нужен код без флага: {CODE_CMD}"
    return f"⛔ Код не подошёл: он уже использован, перевыпущен или не выпускался. Новый код — на сервере: {CODE_CMD}"


def account(tg_id: int, name: str = "", handle: str = "") -> str:
    """Как назвать аккаунт Telegram в уведомлении: имя и короткое имя, иначе номер."""
    if handle:
        return f"«{_e(name)}» (@{_e(handle)})" if name else f"@{_e(handle)}"
    return f"«{_e(name)}»" if name else f"<code>{int(tg_id)}</code>"


def changed(variant: str, who: str, *, dropped: bool = False) -> str:
    """Уведомление остальным аккаунтам администратора: `who` — аккаунт, приславший код;
    `dropped` — адресат отвязан этим кодом."""
    if dropped:
        # новый аккаунт отвязанному не называется: «заменить» делают и тогда, когда прежний аккаунт угнан
        return "🔐 Этот аккаунт больше не администратор сервера: доступ переведён на другой аккаунт кодом, выпущенным на сервере"
    if variant == "replaced":
        return f"🔐 Аккаунт {who} теперь единственный аккаунт администратора сервера"
    return (f"🔐 Администратору сервера добавлен ещё один аккаунт Telegram: {who}.\n"
            "Если это не ты — оставь только свой аккаунт: на сервере <code>sudo awg-bot admin code --replace</code>")
