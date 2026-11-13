"""Помощник тестов: кому событие очереди уйдёт в Telegram и что выпустил шаг.

Место выпуска, переведённое с уведомления на событие, называет участника, а не
аккаунт. Тест, сверявший адресат уведомления (`tg_id`), сверяет аккаунты, на
которые событие доставит интерфейс Telegram, — тем же правилом, что у него
(`awgbot/bot/events/adapter.py`): прежний адресат и новый должны совпасть.
"""
from __future__ import annotations

from datetime import timezone
from typing import Callable

from tests import eventkit


def accounts(services: object, event: object) -> list[int]:
    """Аккаунты Telegram, на которые интерфейс доставит событие (по порядку привязок)."""
    from awgbot.bot.events.adapter import Adapter
    return Adapter(None, services, tz=lambda: timezone.utc)._addresses(event)


def shown(services: object, event: object) -> str:
    """Текст события, как его доставит интерфейс Telegram этой сборки (шаблон тройки, ссылки
    по имени бота и карточкам): для проверок экранирования и ссылок, которых нет в полях."""
    from awgbot.bot.events import href
    from awgbot.bot.events.adapter import Adapter
    return Adapter(None, services, tz=lambda: timezone.utc, href=href.of(services))._text(event)


def fresh(services: object, step: Callable[[], object], kind: str | None = None) -> list:
    """События, которые выпустил шаг `step` (ждущие после него, которых не было до), — по порядку;
    `kind` — только этого события."""
    before = {e.seq for e in eventkit.queued(services)}
    step()
    return [e for e in eventkit.queued(services, kind) if e.seq not in before]


def heard(services: object, step: Callable[[], object]) -> list[tuple[str, int]]:
    """Что сказал шаг и кому: (`kind` или `kind.variant`, аккаунт Telegram) по порядку — сначала
    уведомления, которые шаг вернул (место ещё не переведено), затем события, которые он выпустил
    (по аккаунту на строку: событие участнику уходит на все его аккаунты)."""
    from awgbot.proto import events as ev
    got: list = []

    def run() -> None:
        got.extend(step() or ())

    events = fresh(services, run)
    out = [(ev.name(str(n.kind), str(getattr(n, "variant", ""))), int(n.tg_id)) for n in got if hasattr(n, "tg_id")]
    for e in events:
        out += [(e.name, tg) for tg in accounts(services, e)]
    return out


def sent(services: object, step: Callable[[], object]) -> list:
    """Что шаг отправил бы в чат — по сообщению на аккаунт, по порядку: сначала уведомления, которые шаг
    вернул (место ещё не переведено), — как есть, затем события, которые он выпустил, — так, как их
    отправит интерфейс Telegram: `tg_id`, `text` (шаблон; ссылки — адресами интерфейса, пояс — показа),
    `markup`, `kind`, `variant`, `name`, `role`, `urgency`, `fields`. Для сквозных тестов, которым важно
    само сообщение; событие остаётся в очереди."""
    from types import SimpleNamespace

    from awgbot.bot.events import href, markup
    from awgbot.bot.events.adapter import Adapter
    from awgbot.common import config
    got: list = []

    def run() -> None:
        got.extend(step() or ())

    events = fresh(services, run)
    adapter = Adapter(None, services, tz=lambda: config.TZ, href=href.of(services))
    out = [n for n in got if hasattr(n, "tg_id")]
    for e in events:
        text, keys = adapter._text(e), markup.of(e.actions, e.fields)
        out += [SimpleNamespace(tg_id=tg, text=text, markup=keys, kind=e.kind, variant=e.variant, name=e.name,
                                role=e.role, urgency=e.urgency, fields=e.fields) for tg in adapter._addresses(e)]
    return out
