"""
outbound_keep.py — часть пакета reserve (см. __init__): «мои пользователи» —
приём у резерва сорвался после того, как его процесс открытия сменил мою запись
DNS на резерв (сторона резерва — inbound_keep).

Резерв зону при этом не снимает и доделывает сам; его `st` несёт поле
`in_keep{k, why, at}`, пока не доделано, — я на связи: своему админу громкое
уведомление о сбое с причиной, один раз на эпизод (по `at`).

Клона у резерва нет, а я жив и на связи — он кончает приём и шлёт `down{rec}`:
запись на нём, вернуть её — мне. Возвращаю не сразу по слову, а по живому `st`
резерва после него (`_peer_alive`, `st` позже отметки): резерв моих не несёт —
запись на себя (API — если автоматически; «вручную» — просьба админу), несёт снова
(открыл заново) — отметка снимается, запись не трогаю. Без живого `st` отметка ждёт:
мёртвому или молчащему резерву запись не отдаётся и не отнимается.
"""
from __future__ import annotations

import time

from awgbot.agent.kernel.transit import ServiceError
from awgbot.proto import events as ev
import logging
from typing import Any

log = logging.getLogger("awgbot.services")

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
HOSTING: Any = None                                 # awgbot.domain.services.reserve.state.HOSTING
rk: Any = None                                      # awgbot.domain.notices.reserve_keep — в момент вызова
rn: Any = None                                      # awgbot.domain.notices.reserve — в момент вызова
ReserveOutKeepMixin: Any = None                     # прежний класс-примесь: собирает прежний путь


def reserve_keep_st_in(self, part) -> list:
    """`st.in_keep` резерва: новый эпизод (`at`) — уведомление моему админу."""
    if not isinstance(part, dict) or not part.get("at"):
        return []
    at = str(part.get("at") or "")[:40]
    if str(self.rsv_get("rsv_peer_state").get("keep_told_at") or "") == at:
        return []
    self.rsv_update("rsv_peer_state", keep_told_at=at)
    kind, why = str(part.get("k") or "")[:16], str(part.get("why") or "")[:120]
    log.warning("резерв: у «%s» приём моих пользователей сорвался после смены записи (%s): %s",
                self.reserve_peer_name(), kind, why)
    kept = {"peer": self.reserve_peer_name(), "reason": why}
    if kind == "relaunch":
        self.agent.events.emit(ev.evt_reserveSwitch_peer_kept, "relaunch", kept)
    elif kind == "record":
        self.agent.events.emit(ev.evt_reserveSwitch_peer_kept, "record", kept)
    elif kind == "serve":
        self.agent.events.emit(ev.evt_reserveSwitch_peer_kept, "serve", kept)
    elif kind == "tg":
        self.agent.events.emit(ev.evt_reserveSwitch_peer_kept, "tg", kept)
    else:                                                 # вид не из перечня — общие слова сбоя
        self.agent.events.emit(ev.evt_reserveSwitch_peer_kept, "other", kept)
    return []

def reserve_rec_back_mark(self, reason: str) -> list[tuple]:
    """`down{rec}` резерва: запись на нём, а моих он больше не примет — вернуть запись на
    себя по его живому `st` после этой отметки (`reserve_rec_back_settle`)."""
    self.rsv_update("rsv_out", rec_back={"why": str(reason)[:120], "at_ts": time.time()})
    log.warning("резерв: «%s» не принял моих после смены записи на себя: %s — запись верну по его живому st",
                self.reserve_peer_name(), reason)
    return []

def reserve_rec_back_settle(self) -> list[tuple]:
    """Такт home: отметка `rec_back` и живой `st` резерва после неё."""
    out = self._out()
    rb = out.get("rec_back") if isinstance(out.get("rec_back"), dict) else None
    if not rb:
        return []
    peer = self.reserve_peer_state()
    try:
        fresh = float(peer.get("at_ts") or 0) > float(rb.get("at_ts") or 0)
    except (TypeError, ValueError):
        fresh = False
    if not fresh or not self._peer_alive(peer):
        return []
    self.rsv_update("rsv_out", rec_back=None)
    name = self.reserve_peer_name()
    if str(peer.get("inn") or "idle") in HOSTING:
        log.info("резерв: «%s» снова принимает моих — запись не трогаю", name)
        return []
    return [("live",)] + self._rec_back_switch(str(rb.get("why") or ""))

def _rec_back_switch(self, why: str) -> list[tuple]:
    record, own = self.reserve_dns_name(), self.reserve_own_ip()
    if not record:
        return []
    if not own:
        self._own_unknown_tell()
        return []
    if not self.reserve_dns_automatic():
        self.agent.events.emit(ev.evt_reserveSwitch_dns_record_manual_needed, "back", {"record": record, "address": own})
        return []
    try:
        self.reserve_dns_switch(own)
    except ServiceError as e:
        self.agent.events.emit(ev.evt_reserveSwitch_dns_record_change_failed, "provider_refused",
                               {"record": record, "reason": str(e), "address": own})
        return []
    log.warning("резерв: запись %s возвращена на себя (%s) — «%s» моих не принял: %s", record, own,
                self.reserve_peer_name(), why)
    self.agent.events.emit(ev.evt_reserveSwitch_dns_record_back,
                           fields={"peer": self.reserve_peer_name(), "record": record, "address": own, "reason": why})
    return []
