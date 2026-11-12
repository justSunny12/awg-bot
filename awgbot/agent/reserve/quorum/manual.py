"""
manual.py — часть пакета quorum (см. __init__): решение кандидата, которое не
исполняется из-за DNS-записи второй стороны «вручную».

Большинство сказало «нет» о сервере, а открыть зону без его ключа (по точкам или
по коду) нечем: запись меняет процесс открытия, а конверта DNS в пакете нет.
Решение снимается (`blocked`, `qrel`), как при любом другом предусловии, а
администратору этого сервера — одно уведомление на эпизод: что сервер не
отвечает большинству, что перевести его пользователей сюда нельзя и почему, что
можно сделать. Эпизод кончается фактом «снова видят» (кто-то из голосующих
видит, большинства «нет» нет) — без нового уведомления; отметка — в `rsv_view`,
перезапуск эпизод не повторяет.
"""
from __future__ import annotations

from awgbot.common import config
from awgbot.proto import events as ev
from awgbot.common.quorum import members as qm

from awgbot.agent.kernel.transit import Notification
import logging
from typing import Any

log = logging.getLogger("awgbot.services")

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
Candidate: Any = None                               # awgbot.util.quorum.candidate.Candidate
rq: Any = None                                      # awgbot.domain.notices.reserve_quorum — в момент вызова
ReserveQuorumManualMixin: Any = None                # прежний класс-примесь: собирает прежний путь


def _quorum_take_blocked(self, c: Candidate, why: str) -> list[tuple]:
    """«Забираю» не прошло предусловия открытия: строка журнала, а при записи «вручную» —
    уведомление администратору (один раз на эпизод)."""
    log.warning("кворум: «нет» о «%s» большинством, но открытие не идёт: %s", self.reserve_peer_name(), why)
    if why != self.reserve_dns_manual_why():
        return []
    view = self.rsv_get("rsv_view")
    if (view.get("quo_manual") or {}).get("told"):
        return []
    since = self._quorum_no_since(c)
    self.rsv_update("rsv_view", quo_manual={"told": True, "since": since})
    text = rq.quorum_manual_dns(self.reserve_peer_name(), str(config.SERVER_NAME or ""), since,
                                len(c.no_nodes()), c.v, linked=bool(self.reserve_online()))
    return [("notify", [Notification(tg_id=int(config.ADMIN_ID), text=text, force_sound=True,
                                     kind=ev.evt_reserveQuorum_take_blocked, variant="manual_dns")])]

def _quorum_manual_settle(self, c: Candidate) -> None:
    """Отбой эпизода: сервер снова видят — отметка прочь, молча."""
    if not (self.rsv_get("rsv_view").get("quo_manual") or {}).get("told"):
        return
    if c.see_nodes() and not qm.majority(len(c.no_nodes()), c.v):
        self.rsv_update("rsv_view", quo_manual=None)
        log.info("кворум: «%s» снова видят — эпизод «запись вручную» закрыт", self.reserve_peer_name())

def _quorum_episode_settle(self) -> list[tuple]:
    """Такт кандидата, до его машины: остатки эпизода решения, которые машина сама не снимет, —
    причина запрета автоматического переезда и сказанная ничья, кончившаяся переездом
    (`reserve_quorum_tie_moved`: машину кандидата этот же такт снимет)."""
    self._quorum_auto_block_settle()
    return self.reserve_quorum_tie_moved()

def _quorum_auto_block_settle(self) -> None:
    """Причина «автоматический переезд невозможен» (`rsv_view.auto_block`) — её пишет решение,
    упёршееся в предусловие, и показывает карточка. Живёт, пока жива причина: такт сверяет её с
    ответом той же проверки, что решает переезд (`reserve_auto_block`): ушла — прочь, сменилась —
    нынешняя. Иначе причина эпизода, кончившегося раньше следующего «забираю» (пауза после
    отказа, интервал между переездами), висела бы в карточке до следующей аварии."""
    was = str(self.rsv_get("rsv_view").get("auto_block") or "")
    if not was:
        return
    why = self.reserve_auto_block()
    if why != was:
        self.rsv_update("rsv_view", auto_block=why)


__all__ = ["ReserveQuorumManualMixin"]
