"""admin.py — исполнение `PeerAdmin`: администратор второго сервера по её `st` (описатель `st.admin`) и привязки,
которыми она его называет (порт `identity.PeerNamed`).

Другой отпечаток описателя — роль `peer_admin` у `identity` и переход `peer_admin` одной транзакцией; пустой описатель
— «без смены» (сторона без администратора роль прежнего не снимает — как в 4.2.0); пока решения этой базы пишет вторая
сторона (следование) — смена ждёт возврата эпохи (описатель едет в каждом `st`, смена не теряется). Описатель, не
применившийся из-за привязок у разных участников, пробуется на каждом `st`: так замечается, что совпадение здесь
разобрали; отметку и событие по тому же значению таблица второй раз не ставит. Срыв транзакции не меняет ничего:
следующий `st` повторит.
"""
from __future__ import annotations

import logging
from typing import cast

from awgbot.agent.identity.model import BindingRef
from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.fsm.views import JrnView
from awgbot.agent.reserve.pair._ctx import OWNER, Ctx, NotMine
from awgbot.agent.reserve.pair.model import PeerAdminData
from awgbot.agent.wire import ident
from awgbot.agent.wire.pair.st import St

log = logging.getLogger("awgbot.agent.reserve")


class PeerAdminImpl:
    def __init__(self, c: Ctx) -> None:
        self._c = c

    def named(self) -> tuple[BindingRef, ...]:
        c = self._c
        row = c.engine.row("peer_admin")
        # строка могла остаться названной без пары (база поднята из копии): без пары не назван никто
        if row.state != "named" or not c.store.paired():
            return ()
        return tuple(cast(PeerAdminData, row.data).refs)

    def st_in(self, st: St) -> None:
        c = self._c
        try:
            descriptor = ident.check_descriptor([dict(e) for e in st.admin])
        except ident.IdWireError as e:                    # слово уже проверено разбором — сюда не доходит
            log.warning("резерв: администратор второго сервера в st не по форме (%s)", e.why)
            return
        if not descriptor:
            return
        fp = ident.descriptor_print(descriptor)
        data = cast(PeerAdminData, c.engine.row("peer_admin").data)
        if fp == data.print or not c.store.paired() or self._following():
            return
        try:
            with c.kernel.tx(immediate=True, owner=OWNER) as cur:
                seen = c.admin_seen(descriptor, told=fp == data.clash)
                if not c.engine.send("peer_admin", Event("word:st", seen), cur=cur):
                    raise NotMine("word:st")
        except NotMine:
            return
        except Exception as e:                            # noqa: BLE001 — сессии срыв записи роли не касается
            log.warning("резерв: администратор второго сервера по st не записан (%s) — повторит следующее st",
                        type(e).__name__)

    def _following(self) -> bool:
        e = self._c.engine
        if not any(r.machine == "jrn_meta" for r in e.rows()):
            return False
        return e.view(JrnView).role == "following"


__all__ = ["PeerAdminImpl"]
