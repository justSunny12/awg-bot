"""
agentports_mon.py — порты монитора шлюза (`agent/gw/mon`) над прежним слоем.

Общие (шаги через объект сервисов, база, память, фасады хоста) — из
`agentports_host.py`. Здесь — тревоги с гистерезисом (`domain/alerts` над
базой сервисов — серия линка; правило серий без уведомления — для серий, которые
монитор выпускает событиями), улики выхода наружу (`domain/evidence`), сборка снимка для
канала (`domain/gwsnapshot`: она читает хост, и её подменяют тесты),
месячный накопитель, имя бота шлюза (его ставит на объект сервисов вход
процесса — читается при каждом обращении) и сторона резерва: её миксина у
объекта может не быть — тогда пусто, как прежде.
"""
from __future__ import annotations

from awgbot.domain.gateway import agentports_host as hostports


class Alerts:
    def __init__(self, services) -> None:
        self._s = services

    def streak(self, keys, bad, streak, on_text, off_text, *, loud, critical, kind_on, kind_off, variant):
        from awgbot.domain import alerts
        return alerts.streak_alert(self._s.db, keys, bad, streak, on_text, off_text, loud=loud, critical=critical,
                                   kind_on=kind_on, kind_off=kind_off, variant=variant)

    def advance(self, hi, lo, bad, armed, streak):
        """То же правило серий, что у `streak` и у тревог ресурсов сервера, — без уведомления:
        серии, которые монитор выпускает событиями очереди, ключи держит сам."""
        from awgbot.agent.health import _streak
        counts, word = _streak.advance(_streak.Counts(hi=hi, lo=lo), bad, armed, streak)
        return counts.hi, counts.lo, word


class Evidence:
    def probe(self, threshold):
        from awgbot.domain.evidence import EvidenceProbe
        return EvidenceProbe(threshold)


class Snapshot:
    def collect(self, **kw):
        from awgbot.domain import gwsnapshot
        return gwsnapshot.collect(**kw)


class Month:
    def account(self, acc, rx, tx, month):
        from awgbot.util import monthacc
        return monthacc.account(acc, rx, tx, month)


class Adapter:
    """Имя бота шлюза — атрибуты объекта сервисов, которые ставит вход процесса."""

    def __init__(self, services) -> None:
        self._s = services

    def bot_username(self):
        return getattr(self._s, "bot_username", "")

    def bot_name(self):
        return getattr(self._s, "bot_name", "")

    def bot_on(self) -> bool:
        """Бот шлюза включён — его токен в настройках процесса."""
        from awgbot.common import config
        return bool(config.BOT_TOKEN)


class Reserve:
    def __init__(self, services) -> None:
        self._s = services

    def panel_view(self):
        return self._s.reserve_panel_view() if hasattr(self._s, "reserve_panel_view") else {}

    def quorum_panel_view(self):
        return self._s.quorum_panel_view() if hasattr(self._s, "quorum_panel_view") else {}

    def snapshot(self):
        return self._s.reserve_snapshot() if hasattr(self._s, "reserve_snapshot") else None

    def quorum_snapshot(self):
        return self._s.quorum_snapshot() if hasattr(self._s, "quorum_snapshot") else None

    def srv_ep(self) -> str:
        probe = getattr(self._s, "srvaddr", None)
        return str(probe.seen() or "") if probe is not None else ""


def ports(services):
    from awgbot.agent.gw.mon.ops import Ports
    from awgbot.common import settings
    return Ports(hooks=services, db=hostports.db(services), mem=hostports.Memory(services), guard=hostports.Guard(),
                 facts=hostports.Facts(), kinds=hostports.Kinds(), settings=settings, times=hostports.times(),
                 alerts=Alerts(services), evidence=Evidence(), snap=Snapshot(), month=Month(),
                 adapter=Adapter(services), reserve=Reserve(services), conf=hostports.conf)
