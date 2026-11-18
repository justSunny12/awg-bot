"""Сборка модуля subscription на стенде, подставной почтовый ящик и слова письма — в одном месте.

Стенд — `tests5/people/traffic/_make.py::Area(upto="subscription")`: под модулем настоящие `access`,
`identity`, `users`, `devices`, `blocks`, `traffic` (продление сбрасывает счётчики периода
`traffic.period_reset` в своей транзакции; причины `expiry` и `paused` видны чтением `blocks`).

Что взято из договора: `subscription/api.py` (портов у модуля нет; исполнение порта нижнего
`users.Dependents` — `subscription/serves.py`); нужды от нижних (`people.md` §7.5): `users`, `devices`,
`blocks.profile_put`, `blocks.device_put`, `blocks.device`, `blocks.profile`, `traffic.period_reset`,
`notify.mail.resume_where`, `unread_take`, `reply`, `access.whoami`, `identity.admin`; такты
`subscription.expiry` и `subscription.mail_codes` (§7.9).

Сборка — по докстроке `subscription/build.py`: `build(base, *, users, devices, blocks, traffic, mail,
access, words)`; `mail` — исполнитель договора `notify.mail` (на стенде — `fake(notify.mail Api)`),
`words` — поставщик слов письма по протоколу `subscription/_words.Words` (на стенде — заглушки);
исполнение порта нижнего — `subscription/serves.py::Dependents(subscription_api)`. Дни приостановки и
отсрочки — календарные сутки в поясе показа, конец периода — календарным сдвигом сборки
(`traffic/_make.py::calendar`).
"""
from __future__ import annotations

from typing import Any

from awgbot.agent.notify.mail import api as mail_api
from awgbot.agent.notify.mail.model import Letter, ResumeWhere
from tests5.kit import fake


class Mail:
    """Почтовый ящик за договором `notify.mail`: выход письмом выключен, писем нет, пока тест не скажет."""

    def __init__(self) -> None:
        self.enabled = False
        self.letters: list[Letter] = []
        self.api = fake(mail_api.Api, "notify.mail.Api")
        self.api.answer_with("resume_where", lambda: ResumeWhere(enabled=self.enabled,
                                                                 address="box@example.org" if self.enabled else ""))
        self.api.answer_with("unread_take", self._take)
        self.api.answer("reply", True)

    def _take(self, limit: int = 50) -> list[Letter]:
        out, self.letters = self.letters[:limit], self.letters[limit:]
        return out

    def letter(self, subject: str) -> None:
        self.letters.append(Letter(n=len(self.letters) + 1, subject=subject, sender="owner@example.org"))


def words_of(stack: Any) -> Any:
    """Поставщик слов ответа на письмо с принятым кодом — подставной по протоколу `_words.Words`
    (слова — заглушки: агент их не сочиняет, только передаёт)."""
    def made() -> Any:
        from awgbot.agent.subscription._words import Words
        return fake(Words, "subscription.Words").answer("resumed_letter", ("DUMMY subject", "DUMMY body"))
    if "words" not in stack.ports:
        stack.ports["words"] = made()
    return stack.ports["words"]


def mail_of(stack: Any) -> Mail:
    return stack.ports.setdefault("mail", Mail())


def build_subscription(stack: Any) -> Any:
    """Сборка `subscription` по докстроке `subscription/build.py`."""
    from awgbot.agent.subscription import build as sub_build
    return sub_build.build(stack.base("subscription"), users=stack.users, devices=stack.devices,
                           blocks=stack.blocks, traffic=stack.traffic, mail=mail_of(stack).api, access=stack.access,
                           words=words_of(stack))


def subscription_dependents(api: Any) -> Any:
    """Догадка: исполнение `users.Dependents` — `subscription/serves.py::Dependents(subscription_api)`."""
    from awgbot.agent.subscription import serves as sub_serves
    return sub_serves.Dependents(api)


__all__ = ["Mail", "build_subscription", "mail_of", "subscription_dependents", "words_of"]


# ── состояние операциями договоров ───────────────────────────────────────────

def subscribed(w: Any, tg: int, kind: str | None = "month", name: str = "Ann") -> Any:
    """Активный профиль владельца с аккаунтом `telegram:<tg>` и сроком вида `kind` от «сейчас»."""
    p = w.user(tg, name)
    if kind is not None:
        w.subscription.start(p, kind)
    return p


def expire(w: Any, profile: Any) -> None:
    """Подписка истекла: конец периода — вчера (правка дат администратором), такт сроков прошёл."""
    from datetime import timedelta

    from ..traffic._make import moment
    now = w.clock.now()
    with w.as_(1):
        w.subscription.dates_put(profile, moment(now - timedelta(days=40)), moment(now - timedelta(days=1)),
                                 notify=False)
    w.subscription.expiry_tick(quiet=True)


__all__ += ["expire", "subscribed"]
