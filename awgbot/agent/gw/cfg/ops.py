"""ops.py — исполнение договора gw.cfg: документ сервера на шлюзе.

Применение документа — часть канала (`serves.Part`, слово `cfg`), ответы на вопросы — порт `gw.ask.Asker`
(`serves.Asker`); здесь — чтения документа и памятки, отпечатки для снимка и такт после такта монитора.
"""
from __future__ import annotations

import logging
from typing import Final, get_args

from awgbot.agent.gw.cfg import decide, owed, sections, standing, uplink
from awgbot.agent.gw.cfg.ctx import Ctx
from awgbot.agent.gw.cfg.model import SERVER_NAME, Asked, Document, SectionDone, SectionState
from awgbot.agent.gw.host.model import Env, Plumbing
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan.doc import SECTIONS, Print
from awgbot.agent.wire.gwchan.snapshot import CfgPrints
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.gw.cfg")

_STATES: Final = frozenset(get_args(SectionState))


class Cfg:
    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx

    def document(self) -> Document:
        rec = self._ctx.store.doc()
        gen, digest, at = rec.get("gen"), rec.get("hash"), rec.get("at")
        done: list[SectionDone] = []
        raw = rec.get("sections")
        for item in raw if isinstance(raw, list) else []:
            if isinstance(item, list) and len(item) == 2 and item[0] in SECTIONS and item[1] in _STATES:
                done.append(SectionDone(name=item[0], state=item[1]))
        name = str(self._ctx.conf.get(SERVER_NAME) or "") or str(rec.get("server") or "")
        return Document(gen=gen if isinstance(gen, int) and not isinstance(gen, bool) and gen >= 0 else 0,
                        digest=digest if isinstance(digest, str) else "", server_name=name[:64],
                        sections=tuple(done), at=Moment(at) if isinstance(at, str) and at else None)

    def prints(self, env: Env | None, plumbing: Plumbing) -> CfgPrints:
        return standing.snapshot(self._ctx, env, plumbing)

    def declined(self, section: Asked) -> Print:
        return self._ctx.store.declined().get(section, "")

    def declined_put(self, section: Asked, server_print: Print) -> None:
        decide.remember(self._ctx, section, server_print)

    def tick(self) -> None:
        try:                                              # откат аплинка — до сравнения стоящего с вопросами
            uplink.rolled(self._ctx)
            decide.drop_stale(self._ctx)
            uplink.tick(self._ctx)
        except (HostRefused, ApiError) as e:
            log.warning("шлюз: такт документа: %s", e)
        try:                                              # после лечения такта монитора: снятый им долг — досказ сейчас
            owed.tick(self._ctx)
        except (HostRefused, ApiError) as e:
            log.warning("шлюз: такт документа, досказ ответа: %s", e)
        try:                                              # своим шагом: адаптер не прочитан — аплинк не ждёт
            sections.told(self._ctx)
        except (HostRefused, ApiError) as e:
            log.warning("шлюз: такт документа, итог токена бота: %s", e)


__all__ = ["Cfg"]
