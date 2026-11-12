"""Снимки админа: «🛟 Резерв» у сервера, который несёт пользователей «Beta», а гостевой экземпляр
только читает (эпоху после него взял «Beta») — строка-факт в карточке, «✍️ Вернуть запись гостю»
при недоступном «Beta», диалог с ценой, итог «да», устаревшая кнопка и нажатие без локального канала.

Факт — словом гостя (`reserve_guest_ro_in`), как его принял бы слушатель локального канала;
слушатель с записью слов — заглушка."""
from __future__ import annotations

from awgbot.bot.callbacks import RsvCB

from tests.screens.base import NOW, Shot
from tests.screens.shots_admin_common import _iso
from tests.screens.shots_admin_reserve import RSV, _peer_down, _rsv, _serving

REARM, YES = RsvCB(action="rearm"), RsvCB(action="rearm_yes")


def _read_only(services, mp):
    """Гостевой экземпляр сказал: эпоху после него взял «Beta», он только читает."""
    services.reserve_guest_ro_in({"e": 5, "at": _iso(NOW.replace(hour=13, minute=5))})


class _Srv:
    def connected(self) -> bool:
        return True

    async def send(self, kind, body=None) -> bool:
        return True


def _channel(services, mp):
    from awgbot.runtime.pairlink import guestctl
    mp.setattr(guestctl, "_server", _Srv())


def _no_channel(services, mp):
    from awgbot.runtime.pairlink import guestctl
    mp.setattr(guestctl, "_server", None)


async def _peer_back(services, bot):
    """«Beta» снова на связи между диалогом и «да»."""
    from awgbot.domain.services.reserve import liveness
    services.__dict__["_reserve_liveness"] = liveness.Liveness(state="ok")


def _paired(*then):
    return _rsv(ready=True, gw="rsv", paired=True, then=list(then))


RESERVE_REARM = [
    Shot("adm.rsv.card.ro", role="admin", press=[RSV], data=_paired(_serving, _read_only),
         title="карточка: гостевой экземпляр только читает, «Beta» на связи — строка-факт без кнопки"),
    Shot("adm.rsv.card.rearm", role="admin", press=[RSV], data=_paired(_serving, _read_only, _peer_down),
         title="карточка: гостевой экземпляр только читает, «Beta» недоступен — «✍️ Вернуть запись гостю»"),
    Shot("adm.rsv.rearm", role="admin", press=[RSV, REARM], data=_paired(_serving, _read_only, _peer_down),
         title="«✍️ Вернуть запись гостю»: диалог с ценой, «Отмена» первой"),
    Shot("adm.rsv.rearm.yes", role="admin", press=[RSV, REARM, YES],
         data=_paired(_serving, _read_only, _peer_down, _channel),
         title="«да»: всплывашка, карточка без строки-факта и без кнопки"),
    Shot("adm.rsv.rearm.stale", role="admin",
         steps=[("press", RSV), ("press", REARM), ("call", _peer_back), ("press", YES)],
         data=_paired(_serving, _read_only, _peer_down, _channel),
         title="«да», а «Beta» снова на связи: всплывашка «кнопка устарела», карточка без кнопки"),
    Shot("adm.rsv.rearm.nolink", role="admin", press=[RSV, REARM, YES],
         data=_paired(_serving, _read_only, _peer_down, _no_channel),
         title="«да» без локального канала к гостевому экземпляру: всплывашка, факт на месте"),
]
