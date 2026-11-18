"""_text.py — простая форма события словами шаблона (`render.events`) и перевод строки очереди ядра в
типы договора.

Простая форма — терминалу (`recent`, `pending`) и письму по событию (почтальон очереди): шаблон
события без разметки. Шаблона нет или событие не сошлось с каталогом — запасная строка с именем
события; шаблон отказал или шаблоны не загрузились — та же запасная строка и строка журнала: слова
не теряют ни строку, ни письмо.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import timedelta, timezone, tzinfo
from typing import Final, Mapping

from awgbot.agent.kernel.clock import STORE_TZ
from awgbot.agent.kernel.events import Row
from awgbot.agent.notify.eventq.model import (PAGE, TEXT_MAX, Digest, Event, FlawCode, Group, Kind, Seq, Signal,
                                              Variant)
from awgbot.common import clock as zones
from awgbot.proto.eventq import To
from awgbot.proto.types import Moment
from awgbot.render import events as render

log = logging.getLogger("awgbot.agent.eventq")

_OFFSET: Final = re.compile(r"UTC([+-])(\d{1,2})(?::(\d{2}))?")
_FLAWS: Final[dict[str, FlawCode]] = {"kind": "kind", "variant": "variant", "to": "to", "actions": "actions",
                                      "fields": "fields"}
ACTIONS_MAX: Final = 8
DIGESTS_MAX: Final = 64
GROUPS_MAX: Final = 32
SEQS_MAX: Final = 5000
SIGNALS_MAX: Final = 256


def zone(name: str) -> tzinfo:
    """Пояс показа по имени (`settings.zone`: IANA или «UTC+5»); не разобрать — пояс хранения."""
    tz = zones.load(name)
    if tz is not None:
        return tz
    found = _OFFSET.fullmatch(name.strip())
    if found is not None:
        sign = 1 if found.group(1) == "+" else -1
        return timezone(sign * timedelta(hours=int(found.group(2)), minutes=int(found.group(3) or 0)))
    return timezone.utc if name.strip() == "UTC" else STORE_TZ


def _name(kind: str, variant: str) -> str:
    return f"{kind}.{variant}" if variant else kind


def plain(row: Row, tz: tzinfo) -> str:
    """Простая форма события строки очереди."""
    name = _name(row.kind, row.variant)
    try:
        tpl = None if row.flaw else render.find(row.kind, row.variant, row.to.role)
    except Exception as e:                            # noqa: BLE001 — шаблоны не загрузились: строка не теряется
        log.error("шаблоны событий не загружены (%s): %s — запасная строка", name, e)
        tpl = None
    if tpl is None:
        return render.plain(render.fallback(name))[:TEXT_MAX]
    try:
        return tpl.plain(row.fields, tz)[:TEXT_MAX]
    except Exception as e:                            # noqa: BLE001 — слова не теряют строку
        log.error("шаблон события %s отказал: %s", name, e)
        return render.plain(render.fallback(name))[:TEXT_MAX]


def _fields(fields: Mapping[str, object]) -> str:
    return json.dumps(dict(fields), ensure_ascii=False, sort_keys=True, default=str)


def _moment(text: str) -> Moment | None:
    return Moment(text) if text else None


def event(row: Row) -> Event:
    """Строка очереди ядра — строкой договора подписчику."""
    return Event(seq=Seq(row.seq), eid=Seq(row.eid), at=Moment(row.at), kind=Kind(row.kind),
                 variant=Variant(row.variant), to=row.to, urgency=row.urgency, fields=_fields(row.fields),
                 thread=row.thread[:128], until=_moment(row.until), mailed=_moment(row.mailed), by_mail=row.by_mail,
                 flaw=_FLAWS.get(row.flaw, "kind" if row.flaw else ""),
                 actions=tuple(a[:32] for a in row.actions[:ACTIONS_MAX]), live=row.live[:128], live_end=row.live_end)


def digest(raw: tuple[To, Mapping[str, int], tuple[int, ...], int]) -> Digest:
    """Сводка ядра («кому, группы, строки, сколько ушло письмом») — сводкой договора."""
    to, groups, seqs, mailed = raw
    return Digest(to=to, groups=tuple(Group(name=g[:32], count=max(1, int(n))) for g, n in groups.items())[:GROUPS_MAX],
                  seqs=tuple(Seq(s) for s in seqs[:SEQS_MAX]), mailed=max(0, int(mailed)))


def signal(n: int, name: str, fields: Mapping[str, object]) -> Signal:
    return Signal(n=n, name=Kind(name), fields=_fields(fields))


__all__ = ["ACTIONS_MAX", "DIGESTS_MAX", "PAGE", "SIGNALS_MAX", "digest", "event", "plain", "signal", "zone"]
