"""Помощник тестов: уведомления — по именам событий, а не по фразам.

Тест проводки проверяет, что случилось и кому об этом сказано: имя события,
вариант, адресат, сколько раз. Текст для человека проверяется один раз — у
функции текста; цитата фразы в тесте проводки красит его при каждой правке слов.
"""
from __future__ import annotations

from typing import Iterable

from awgbot.proto import events as ev


def _notes(items: Iterable[object]) -> list[object]:
    """Уведомления из перечня: сами уведомления или действия вида («notify», [уведомления])."""
    out: list[object] = []
    for item in items or ():
        if isinstance(item, tuple) and len(item) == 2 and isinstance(item[1], (list, tuple)):
            out.extend(item[1])
        elif hasattr(item, "kind") and hasattr(item, "tg_id"):
            out.append(item)
    return out


def events(items: Iterable[object]) -> list[tuple[str, str, int]]:
    """(имя события, вариант, адресат) каждого уведомления — по порядку. Уведомление
    без имени — отказ: место выпуска ещё не названо, и тест по нему ничего не проверит."""
    out = []
    for note in _notes(items):
        kind, variant = str(getattr(note, "kind")), str(getattr(note, "variant", ""))
        assert kind, f"уведомление без имени события: {str(getattr(note, 'text', ''))[:80]!r}"
        problem = ev.problem(kind, variant)
        assert problem is None, f"уведомление {ev.name(kind, variant)!r} не из каталога событий ({problem})"
        out.append((kind, variant, int(getattr(note, "tg_id"))))
    return out


def names(items: Iterable[object]) -> list[str]:
    """Записи событий по порядку: `kind` или `kind.variant`."""
    return [ev.name(kind, variant) for kind, variant, _to in events(items)]


def of(items: Iterable[object], kind: str, variant: str | None = None) -> list[object]:
    """Уведомления события `kind` (и варианта, если назван) — сами объекты, для проверки
    адресата, звука и полей."""
    return [n for n in _notes(items) if getattr(n, "kind") == kind
            and (variant is None or getattr(n, "variant", "") == variant)]


def to(items: Iterable[object], kind: str, variant: str | None = None) -> list[int]:
    """Кому ушло событие `kind` — адресаты по порядку."""
    return [int(getattr(n, "tg_id")) for n in of(items, kind, variant)]


# ── события в очереди агента ─────────────────────────────────────────────────
# Место выпуска, переведённое на очередь, уведомлений не возвращает: событие лежит в
# очереди сборки (`services.agent.events` или сама очередь) и ждёт интерфейс. Тест
# читает очередь: что выпущено, кому (роль и участник), с какими полями; доставку
# («дошло» / «канал не ответил») называет сам — `ack`.

def _queue(src: object):
    """Очередь событий: сама очередь, сборка агента или прежний слой над ней."""
    for hop in ("agent", "events"):
        src = getattr(src, hop, src)
    assert hasattr(src, "pending") and hasattr(src, "ack"), f"очереди событий здесь нет: {src!r}"
    return src


def queued(src: object, kind: str | None = None, variant: str | None = None) -> list:
    """Ждущие события очереди по порядку выпуска — строки `Event` (поля `kind`, `variant`,
    `role`, `pid`, `urgency`, `fields`, `actions`); `kind`, `variant` — только этого события."""
    rows = _queue(src).pending()
    return [e for e in rows if (kind is None or e.kind == kind) and (variant is None or e.variant == variant)]


def said(src: object) -> list[tuple[str, str, str, int]]:
    """(имя события, вариант, роль, участник) каждого ждущего события — по порядку."""
    return [(e.kind, e.variant, e.role, e.pid) for e in queued(src)]


def said_names(src: object, role: str | None = None) -> list[str]:
    """Записи ждущих событий по порядку: `kind` или `kind.variant`; `role` — только этой роли."""
    return [e.name for e in queued(src) if role is None or e.role == role]


def ack(src: object, event: object, outcome: str = "delivered", channel: str = "test") -> bool:
    """Назвать очереди исход доставки события: `delivered` (исполнится действие «после
    доставки»), `failed_network`, `failed_other`."""
    return bool(_queue(src).ack(channel, int(getattr(event, "seq")), outcome))


def ack_all(src: object, outcome: str = "delivered", channel: str = "test") -> list:
    """Тот же исход всем ждущим; ответ — события, чей исход очередь приняла."""
    return [e for e in queued(src) if ack(src, e, outcome, channel)]


def take(src: object) -> list:
    """Забрать ждущие события из очереди: ответ — они же по порядку, в очереди их больше нет.
    Действие «после доставки» НЕ исполняется (события сняты как «не доставить»): для тестов
    по шагам — что выпустил именно этот шаг."""
    rows = queued(src)
    for e in rows:
        ack(src, e, "failed_other")
    return rows


def taken(src: object) -> list[tuple[str, str, str, int]]:
    """`take` в виде (имя события, вариант, роль, участник)."""
    return [(e.kind, e.variant, e.role, e.pid) for e in take(src)]


async def deliver(services: object, bot: object, *, tz=None) -> list:
    """Такт интерфейса Telegram над очередью: ждущие события — в `bot` текстом шаблона, исход —
    очереди. Для тестов сквозного пути, где важно само сообщение в чате; ответ — события, что
    ждали до такта."""
    import asyncio
    from datetime import timezone

    from awgbot.bot import notifier
    from awgbot.bot.events import href
    from awgbot.bot.events.adapter import Adapter

    before = queued(services)
    pace = notifier._BATCH_PACING_SECONDS
    notifier._BATCH_PACING_SECONDS = 0
    try:
        adapter = Adapter(bot, services, tz=lambda: tz or timezone.utc, href=href.of(services))
        await adapter.tick()
        for _ in range(500):
            if not adapter._inflight:
                break
            await asyncio.sleep(0.01)
        assert not adapter._inflight, "интерфейс не назвал исход доставки"
    finally:
        notifier._BATCH_PACING_SECONDS = pace
    return before


def queue_at(path: object):
    """Настоящая очередь событий над своей временной базой (`path` — файл в `tmp_path`): для
    тестов тел с подставным `self`, у которого нет сборки агента — её кладут ему как
    `self.agent = SimpleNamespace(events=eventkit.queue_at(tmp_path / "ev.db"))`. Строгая: событие
    не по каталогу — отказ на месте выпуска."""
    from awgbot.agent.kernel import tables
    from awgbot.agent.kernel.db import Kernel
    from awgbot.agent.kernel.events import Events

    kernel = Kernel(path, busy_timeout_ms=50)
    with kernel.tx(immediate=True):
        tables.ensure_services(kernel.conn())
    return Events(kernel, strict=True)


def update_offer(tag: str, body: str, installed: str | None = None) -> str:
    """Слова уведомления «доступна версия», какими их покажет шаблон события: тег цели, её журнал,
    от чего (не названо — выпуск этой установки) и место выпусков из настроек."""
    from awgbot.common import config
    from awgbot.domain.notices.updates import _repo
    from awgbot.render import updates as words
    return words.available(tag, body, installed if installed is not None else config.INSTALLED_VERSION,
                           _repo() if tag else "")
