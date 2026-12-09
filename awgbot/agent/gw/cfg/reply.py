"""reply.py — ответ серверу `cfg_ack` и итог документа: что применено, что ждёт человека, что отклонено, что не
применилось и почему (коды `wire.gwchan.reasons.CfgWhy`), временный ли отказ.

Ответ уходит очередью канала (`gw.channel.queue`): слово обязано дойти — транзакция могла перезапустить линк, и
сессия, по которой пришёл документ, умерла; тогда ответ уйдёт первым словом новой сессии. Ответ человека на вопрос
и ответ на документ не перетирают друг друга — уходят по порядку.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Final, Literal, Mapping

from awgbot.agent.gw.cfg.ctx import Ctx
from awgbot.agent.gw.cfg.model import DocNote, Note
from awgbot.agent.gw.host.model import UPLINK_PROBE_S, ApplyBack, Applied, UplinkPut
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan import doc
from awgbot.agent.wire.gwchan.doc import Print, SectionName
from awgbot.agent.wire.gwchan.reasons import CfgWhy, Reason
from awgbot.proto.errors import ApiError
from awgbot.proto.types import sys_text

log = logging.getLogger("awgbot.agent.gw.cfg")

# внутренние коды транзакции env + link → коды провода; `unknown` (исход записи неизвестен, с `retry`) — тем же
# словом провода; служба хоста не запустила скрипт линка — `host`, долг перевыставления не записан в базу — `write`
_APPLY_WHY: Final[Mapping[str, CfgWhy]] = {
    "still_applying": "busy", "busy": "busy", "unit_write": "unit", "store_write": "write", "reassert": "unit",
    "link_write": "write", "link_refused": "link_down", "link_not_run": "host", "no_handshake": "link_down",
    "unknown": "unknown"}
# шаги отката, которые не удались, → разделы, чьё прежнее значение не вернулось (`cfg_ack.unreverted`)
_BACK: Final[Mapping[ApplyBack, tuple[SectionName, ...]]] = {
    "": (), "unit_restore": ("env",), "link_restore": ("link",), "unit_link_restore": ("env", "link")}


@dataclass
class Outcome:
    """Итог документа по разделам; `changed` — что сменилось (заголовок итога: разделы, а вместо `env` — строки юнита
    строчными именами ключей), `notes` — пояснения;
    `switched` — бот сменён (итог документа слал бы ещё прежний бот); `bot_memo` — памятка раздела `bot` после
    применения, `None` — не трогать (`tell` в ней — новый бот скажет о себе событием после итога);
    `finished` — документ довёл сопряжение; `unreverted` — разделы из `failed`, чьё прежнее значение не вернулось
    (серверу — только с окончательным отказом: при `retry` состояние переходное, документ придёт снова)."""
    gen: int
    digest: Print
    applied: list[SectionName] = field(default_factory=list)
    wait: dict[SectionName, Print] = field(default_factory=dict)
    declined: dict[SectionName, Print] = field(default_factory=dict)
    failed: dict[SectionName | Literal["*"], Reason] = field(default_factory=dict)
    changed: list[str] = field(default_factory=list)
    notes: list[Note] = field(default_factory=list)
    retry: bool = False
    switched: bool = False
    bot_memo: dict[str, object] | None = None
    finished: bool = False
    unreverted: list[SectionName] = field(default_factory=list)

    def ok(self, section: SectionName, changed: bool = False) -> None:
        if section not in self.applied:
            self.applied.append(section)
        if changed and section not in self.changed:
            self.changed.append(section)

    def mark(self, what: str) -> None:
        """Сменилось то, что не раздел целиком (строка юнита обвязки)."""
        if what not in self.changed:
            self.changed.append(what)

    def note(self, code: DocNote, detail: str = "", names: tuple[str, ...] = ()) -> None:
        self.notes.append(Note(code=code, detail=sys_text(detail), names=tuple(names)))

    def ack(self) -> doc.Ack:
        return doc.Ack(gen=self.gen, hash=self.digest, applied=tuple(self.applied), wait=dict(self.wait),
                       declined=dict(self.declined), failed=dict(self.failed), retry=self.retry,
                       unreverted=() if self.retry else tuple(self.unreverted))


def reason(code: CfgWhy, *, k: str = "", n: int = 0, d: str = "") -> Reason:
    return Reason(c=code, k=k, n=n, d=sys_text(d))


def refused(e: HostRefused | ApiError) -> Reason:
    """Отказ соседа или службы хоста — кодом `host`, текст системы отдельно (без значений секретов)."""
    if isinstance(e, HostRefused):
        return reason("host", k=e.refusal.why, d=e.refusal.detail)
    return reason("host", k=str(e.data.get("why") or e.name))


def applied_why(got: Applied) -> Reason:
    return reason(_APPLY_WHY.get(got.why, "unknown"), k=got.why, d=got.detail)


def unreverted(got: Applied) -> tuple[SectionName, ...]:
    """Разделы, чьё прежнее значение откат транзакции env + link не вернул."""
    return _BACK.get(got.back, ())


def uplink_why(put: UplinkPut) -> Reason:
    """Аплинк не встал: скрипт не принял — `host` (код обвязки — `k`); не поднялся или откат — `uplink_down`."""
    if put.state == "refused":
        return reason("host", k=put.why, d=put.detail)
    return reason("uplink_down", k=put.why, n=UPLINK_PROBE_S if put.why == "no_handshake" else 0,
                  d=put.detail or put.back_detail)


def queue(ctx: Ctx, ack: doc.Ack) -> None:
    """Ответ — в очередь канала: обязан дойти, по порядку."""
    try:
        ctx.channel.queue("cfg_ack", doc.ack_build(ack))
    except (HostRefused, ApiError, ValueError) as e:
        log.warning("шлюз: ответ серверу на документ №%s не поставлен в очередь: %s", ack.gen, e)


def one(ctx: Ctx, gen: int, digest: str, section: SectionName, *, applied: bool = False, declined: Print = "",
        failed: Reason | None = None) -> None:
    """Ответ по одному разделу документа, который спросил (решение человека, аварийная постановка)."""
    queue(ctx, doc.Ack(gen=int(gen), hash=str(digest), applied=(section,) if applied else (),
                       wait={}, declined={section: declined} if declined else {},
                       failed={section: failed} if failed is not None else {}))


__all__ = ["Outcome", "applied_why", "one", "queue", "reason", "refused", "unreverted", "uplink_why"]
