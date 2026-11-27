"""service.py — тексты событий службы: смена аккаунтов администратора.

Слова те же, что у прежних функций текста (`domain/notices/adminaccess`): там
они теперь берутся отсюда. Аккаунт — из привязки `account` события. Аккаунтам,
снятым кодом «заменить», пишет интерфейс по ответу операции (`DROPPED`), а не
событие. Уборка журнала действий человеку не говорится — шаблона у неё нет.
"""
from __future__ import annotations

from awgbot.proto import events as ev
from awgbot.render.events import Shown, template
from awgbot.render.words import esc_q


def account(subject: object, name: str = "", handle: str = "") -> str:
    """Как назвать аккаунт Telegram в уведомлении: имя и короткое имя, иначе номер."""
    if handle:
        return f"«{esc_q(name)}» (@{esc_q(handle)})" if name else f"@{esc_q(handle)}"
    return f"«{esc_q(name)}»" if name else f"<code>{esc_q(subject)}</code>"


DROPPED = ("🔐 Этот аккаунт больше не администратор сервера: доступ переведён на другой аккаунт кодом, "
           "выпущенным на сервере")


def replaced(who: str) -> str:
    return f"🔐 Аккаунт {who} теперь единственный аккаунт администратора сервера"


def added(who: str) -> str:
    return (f"🔐 Администратору сервера добавлен ещё один аккаунт Telegram: {who}.\n"
            "Если это не ты — оставь только свой аккаунт: на сервере <code>sudo awg-bot admin code --replace</code>")


def _who(s: Shown) -> str:
    bound = s.get("account")
    got = bound if isinstance(bound, dict) else {}
    return account(got.get("subject") or 0, str(got.get("name") or ""), str(got.get("handle") or ""))


@template(ev.evt_service_admin_access_changed, variants=["added"])
def _added(s: Shown) -> str:
    return added(_who(s))


@template(ev.evt_service_admin_access_changed, variants=["replaced"])
def _replaced(s: Shown) -> str:
    return replaced(_who(s))
