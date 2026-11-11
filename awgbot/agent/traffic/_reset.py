"""_reset.py — начало месяца: архив закрытого месяца, обнуление месячных
счётчиков, добавки и отметок уведомлений, снятие причин по трафику.

Причина `expiry` не трогается — у подписки свой цикл. Кому сказать: владельцу —
предел профиля и свои устройства с пределом; держателю — переданные ему
устройства с пределом (разных владельцев — одним словом на держателя);
устройства и профили без пределов в слове не называются, пустого слова нет.
"""
from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.traffic import _rf
from awgbot.agent.traffic.model import ResetReport, Tell, Ym
from awgbot.agent.traffic.store import Store
from awgbot.proto.types import Bytes

if TYPE_CHECKING:
    from awgbot.agent.traffic.ops import Ports


def run(store: Store, ports: "Ports", clock: Clock, month: Ym, *, force: bool = False) -> ResetReport | None:
    """`month` — начинающийся месяц; его отметка проверяется в той же транзакции,
    что сброс и запись отметки: такт и догон на старте, сойдясь, сбросят месяц
    один раз. `force` — без проверки отметки."""
    now = clock.now()                                    # пояс показа: месяц — календарный
    closed = (now.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    tell: list[Tell] = []
    held: dict[ProfileId, list[DeviceId]] = {}           # держатель → его устройства с пределом
    # одной транзакцией: и один fsync, и падение посередине не оставит половину
    # профилей сброшенной; замок записи с первого чтения — причина предела по
    # счётчикам, прочитанным до сброса, не ляжет после него
    with store.tx(immediate=True):
        if not force:
            last = store.state_get("last_monthly_reset")
            if last and last >= month:
                return None
        at = clock.moment()
        store.month_archive(closed, {d.device: d.profile for d in ports.devices.all()}, at)
        rx, tx = _rf.month_total(store)
        store.server_rf_archive(closed, rx, tx, at)
        store.state_put(_rf.MONTH_RX, "0")
        store.state_put(_rf.MONTH_TX, "0")
        store.month_zero(month)                          # и отметка месяца — тем же коммитом
        for prof in ports.profiles.owners():
            pid = prof.profile
            quota = store.quota(pid)
            store.bonus_put(pid, 0, False)
            store.marks_clear(pid)
            ports.blocks.profile_put(pid, "traffic_profile", False)
            own: list[DeviceId] = []                     # свои (не переданные) устройства с пределом
            devs = ports.devices.of_profile(pid, False)
            limits = store.counters(d.device for d in devs)
            for dev in devs:
                # сброс снимает обе причины по трафику: свою и следом за профилем
                ports.blocks.device_put(dev.device, "traffic_device", False)
                ports.blocks.device_put(dev.device, "traffic_profile", False)
                lim = limits[dev.device].limit if dev.device in limits else 0
                if dev.holder is not None:
                    if lim > 0:
                        held.setdefault(dev.holder, []).append(dev.device)
                elif lim > 0:
                    own.append(dev.device)
            limit = quota.limit if quota is not None else 0
            if limit > 0 or own:
                tell.append(Tell(to="owner", what="month_reset", profile=pid, limit=Bytes(limit), devices=tuple(own)))
    for holder, devices in held.items():
        tell.append(Tell(to="holder", what="month_reset", profile=holder, devices=tuple(devices)))
    return ResetReport(month=closed, tell=tell)
