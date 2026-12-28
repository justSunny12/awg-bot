"""reply.py — ответ серверу `cfg_ack` и итог документа: что применено, что не применилось и почему (коды
`wire.gwchan.reasons.CfgWhy`), временный ли отказ; собирает ответ одна функция `ack`.

Ответ уходит очередью канала (`gw.channel.queue`): слово обязано дойти — транзакция могла перезапустить линк, и
сессия, по которой пришёл документ, умерла; тогда ответ уйдёт первым словом новой сессии. Ответ такта (аплинк,
поставленный тактом; досказ после долга) и ответ на документ не перетирают друг друга — уходят по порядку: ответ
такта ставится под замком `answering` (`ctx.py`), занят — его скажет применяемый документ или следующий такт.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Final, Literal, Mapping, Sequence

from awgbot.agent.gw.cfg.ctx import Ctx
from awgbot.agent.gw.cfg.model import DocNote, Note
from awgbot.agent.gw.host.model import LINK_PROBE_S, UPLINK_PROBE_S, ApplyBack, Applied, UplinkPut
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan import doc
from awgbot.agent.wire.gwchan.doc import Print, SectionName
from awgbot.agent.wire.gwchan.reasons import CfgWhy, Reason
from awgbot.proto.errors import ApiError
from awgbot.proto.types import OS_TEXT_MAX, sys_text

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


# что меняет в документе включение и выключение VPN за шлюзом
_TRANSIT: Final = frozenset({"lan_mode", "lan_subnets", "resolver", "peer_lan_nets", "link"})


def worth_saying(changed: Sequence[str], notes: Sequence[object]) -> bool:
    """Говорить ли «конфигурация обновлена». Режим VPN за шлюзом переключают в боте, и ответ там уже получен — второе
    сообщение о том же лишнее; пояснение или другая перемена вместе с ним — говорятся."""
    return bool(notes) or bool(changed) and not ("lan_mode" in changed and _TRANSIT.issuperset(changed))


@dataclass
class Outcome:
    """Итог документа по разделам; `changed` — что сменилось (заголовок итога: разделы, а вместо `env` — строки юнита
    строчными именами ключей), `notes` — пояснения;
    `unreverted` — разделы из `failed`, чьё прежнее значение не вернулось
    (серверу — только с окончательным отказом: при `retry` состояние переходное, документ придёт снова);
    `owed` — итог env + link остался за долгом перевыставления: файлы стоят как в документе, обвязка по ним не
    подтверждена (отказ перевыставления при пустом `changed` или `retry{still_applying}`) — окончательное «применено»
    доскажет такт, когда долг снят (`gw/cfg/owed.py`)."""
    gen: int
    digest: Print
    applied: list[SectionName] = field(default_factory=list)
    failed: dict[SectionName | Literal["*"], Reason] = field(default_factory=dict)
    changed: list[str] = field(default_factory=list)
    notes: list[Note] = field(default_factory=list)
    retry: bool = False
    unreverted: list[SectionName] = field(default_factory=list)
    owed: bool = False

    def ok(self, section: SectionName, changed: bool = False) -> None:
        if section not in self.applied:
            self.applied.append(section)
        if changed and section not in self.changed:
            self.changed.append(section)

    def mark(self, what: str) -> None:
        """Сменилось то, что не раздел целиком (строка юнита обвязки)."""
        if what not in self.changed:
            self.changed.append(what)

    def note(self, code: DocNote, detail: str = "", names: tuple[str, ...] = (), why: Reason | None = None) -> None:
        self.notes.append(note(code, detail, names, why))

    def ack(self) -> doc.Ack:
        return ack(self.gen, self.digest, applied=self.applied, failed=self.failed, retry=self.retry,
                   unreverted=() if self.retry else self.unreverted)


def ack(gen: int, digest: str, *, applied: Sequence[SectionName] = (),
        failed: Mapping[SectionName | Literal["*"], Reason] | None = None, retry: bool = False,
        unreverted: Sequence[SectionName] = ()) -> doc.Ack:
    """Слово `cfg_ack`."""
    return doc.Ack(gen=int(gen), hash=str(digest), applied=tuple(applied),
                   failed=dict(failed or {}), retry=retry, unreverted=tuple(unreverted))


def note(code: DocNote, detail: str = "", names: tuple[str, ...] = (), why: Reason | None = None) -> Note:
    """Пояснение итога с причиной `why` (код, о чём, число; текст системы — `detail`)."""
    if why is None:
        return Note(code=code, detail=sys_text(detail), names=tuple(names))
    return Note(code=code, detail=sys_text(detail), names=tuple(names), reason=why.c, key=why.k, n=int(why.n))


def note_fields(n: Note) -> dict[str, object]:
    """Пояснение строкой события `evt_gateway_cfg_applied.notes`: пустые части не называются."""
    out: dict[str, object] = {"code": n.code}
    for name, val in (("os", sys_text(n.detail, OS_TEXT_MAX) if n.detail else ""), ("names", ", ".join(n.names)), ("reason", n.reason), ("key", n.key)):
        if val:
            out[name] = val
    if n.n > 0:
        out["n"] = n.n
    return out


def reason(code: CfgWhy, *, k: str = "", n: int = 0, d: str = "") -> Reason:
    return Reason(c=code, k=k, n=n, d=sys_text(d))


def refused(e: HostRefused | ApiError) -> Reason:
    """Отказ соседа или службы хоста — кодом `host`, текст системы отдельно (без значений секретов)."""
    if isinstance(e, HostRefused):
        return reason("host", k=e.refusal.why, d=e.refusal.detail)
    return reason("host", k=str(e.data.get("why") or e.name))


def applied_why(got: Applied) -> Reason:
    """Код провода по внутреннему; линк не поднялся по рукопожатию — со сроком пробы (`n`), как у аплинка."""
    return reason(_APPLY_WHY.get(got.why, "unknown"), k=got.why, n=LINK_PROBE_S if got.why == "no_handshake" else 0,
                  d=got.detail)


def unreverted(got: Applied) -> tuple[SectionName, ...]:
    """Разделы, чьё прежнее значение откат транзакции env + link не вернул."""
    return _BACK.get(got.back, ())


def uplink_why(put: UplinkPut) -> Reason:
    """Аплинк не встал: скрипт не принял — `host` (код обвязки — `k`); не поднялся или откат — `uplink_down`.
    Прежний не вернулся, и названо почему — причина и текст системы отката: сервер говорит именно о невернувшемся
    прежнем (срок пробы — по-прежнему о новом)."""
    if put.state == "refused":
        return reason("host", k=put.why, d=put.detail)
    n = UPLINK_PROBE_S if put.why == "no_handshake" else 0
    if put.state == "revert_failed" and put.back_why:
        return reason("uplink_down", k=put.back_why, n=n, d=put.back_detail)
    return reason("uplink_down", k=put.why, n=n, d=put.detail or put.back_detail)


def queue(ctx: Ctx, ack: doc.Ack) -> bool:
    """Ответ — в очередь канала: обязан дойти, по порядку. Ответ — поставлен ли (прочие отказы базы — наверх)."""
    try:
        ctx.channel.queue("cfg_ack", doc.ack_build(ack))
    except (HostRefused, ApiError, ValueError) as e:
        log.warning("шлюз: ответ серверу на документ №%s не поставлен в очередь: %s", ack.gen, e)
        return False
    return True


def one(ctx: Ctx, gen: int, digest: str, section: SectionName) -> None:
    """«Применено» по одному разделу документа, который его прислал (аплинк, поставленный тактом)."""
    queue(ctx, ack(gen, digest, applied=(section,)))


__all__ = ["Outcome", "ack", "applied_why", "note", "note_fields", "one", "queue", "reason", "refused", "unreverted",
           "uplink_why"]
