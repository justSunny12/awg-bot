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
from datetime import tzinfo
from typing import Final, Mapping

from awgbot.agent.kernel.clock import STORE_TZ
from awgbot.agent.kernel.events import Fold, Row
from awgbot.agent.notify.eventq.needs import Sources
from awgbot.agent.notify.eventq.model import (PAGE, TEXT_MAX, Digest, Event, FlawCode, Group, Kind, Seq, Signal, Slot,
                                              Variant)
from awgbot.common import clock as zones
from awgbot.proto.types import Moment
from awgbot.render import events as render

log = logging.getLogger("awgbot.agent.eventq")

_FLAWS: Final[dict[str, FlawCode]] = {"kind": "kind", "variant": "variant", "to": "to", "actions": "actions",
                                      "fields": "fields"}
ACTIONS_MAX: Final = 8
DIGESTS_MAX: Final = 64
GROUPS_MAX: Final = 32
SEQS_MAX: Final = 5000
SIGNALS_MAX: Final = 256


def zone(name: str) -> tzinfo:
    """Пояс показа по имени (`settings.zone`: IANA или «UTC+5»); не разобрать (и смещение вне суток) —
    пояс хранения: тихие часы и письмо не падают на имени, которое не разобрать."""
    return zones.show_zone(name, STORE_TZ)


def _name(kind: str, variant: str) -> str:
    return f"{kind}.{variant}" if variant else kind


class Plain:
    """Простая форма строк одного ответа (одно письмо, один ответ терминалу): строка шлюза (`row.src`) — с первой
    строкой «какой шлюз сказал». Имя, подпись и момент заведения слота — портом `sources`, раз на слот за ответ.
    Слота нет или строка принята (`row.got`) раньше его заведения — сказал прежний шлюз этого номера, его больше
    нет: номер с пометкой, без имени нынешнего; нет порта или порт отказал — номер слота."""

    def __init__(self, tz: tzinfo, sources: Sources | None = None) -> None:
        self._tz: Final = tz
        self._sources: Final = sources
        self._named: dict[int, tuple[str, str, str] | None] = {}
        self._failed: set[int] = set()

    def __call__(self, row: Row) -> str:
        text = _plain(row, self._tz)
        if not row.src:
            return text
        if self._sources is None or row.src in self._failed:
            return render.from_gateway(text, row.src)[:TEXT_MAX]
        if row.src not in self._named:
            try:
                self._named[row.src] = self._sources.name(row.src)
            except Exception as e:                    # noqa: BLE001 — без имени строка всё равно уходит
                log.warning("имя шлюза %d для события не узнать: %s — номером", row.src, e)
                self._failed.add(row.src)
                return render.from_gateway(text, row.src)[:TEXT_MAX]
        named = self._named[row.src]
        # моменты хранения одного пояса сравниваются строкой (как у очереди)
        if named is None or row.got < named[2]:
            return render.from_gateway(text, row.src, gone=True)[:TEXT_MAX]
        return render.from_gateway(text, row.src, named[0], named[1])[:TEXT_MAX]


def _plain(row: Row, tz: tzinfo) -> str:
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


def slot(src: int) -> Slot | None:
    """Источник строки очереди — слотом договора: 0 (событие этой установки) — нет."""
    return Slot(src) if src else None


def event(row: Row, quiet: bool = False) -> Event:
    """Строка очереди ядра — строкой договора подписчику; `quiet` — доставить без звука (`_quiet`)."""
    return Event(seq=Seq(row.seq), eid=Seq(row.eid), at=Moment(row.at), kind=Kind(row.kind),
                 variant=Variant(row.variant), to=row.to, urgency=row.urgency, fields=_fields(row.fields),
                 thread=row.thread[:128], until=_moment(row.until), mailed=_moment(row.mailed), by_mail=row.by_mail,
                 flaw=_FLAWS.get(row.flaw, "kind" if row.flaw else ""),
                 actions=tuple(a[:32] for a in row.actions[:ACTIONS_MAX]), live=row.live[:128], live_end=row.live_end,
                 quiet=quiet, slot=slot(row.src))


def digest(raw: Fold, quiet: bool = False) -> Digest:
    """Сводка ядра — сводкой договора; `quiet` — доставить без звука (`_quiet` по старшей срочности)."""
    return Digest(to=raw.to,
                  groups=tuple(Group(name=g[:32], count=max(1, int(n))) for g, n in raw.groups.items())[:GROUPS_MAX],
                  seqs=tuple(Seq(s) for s in raw.seqs[:SEQS_MAX]), mailed=max(0, int(raw.mailed)), quiet=quiet,
                  slot=slot(raw.src))


def signal(n: int, name: str, fields: Mapping[str, object]) -> Signal:
    return Signal(n=n, name=Kind(name), fields=_fields(fields))


__all__ = ["ACTIONS_MAX", "DIGESTS_MAX", "PAGE", "SIGNALS_MAX", "Plain", "digest", "event", "signal", "slot", "zone"]
