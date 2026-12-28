"""remarks.py — замечания при запуске модуля peers.

- `autostart_off` — юнит подъёма основного интерфейса не включён на автозагрузку: после перезагрузки
  хоста туннели не поднимутся, а узнать об этом можно было бы только перезагрузкой (данные: `iface`,
  `state` — слово systemd; файла юнита нет — `not-found`). systemd не ответил службе хоста или она
  сама не ответила — замечания нет: без факта его не пишут.
- `silent` — основной интерфейс не поднят в ядре (`iface`); служба хоста молчит — замечания нет.
- `conf_unreadable` — конфиг основного интерфейса не читается (`iface`; `why` — `absent`, когда файла нет:
  служба хоста отвечает на это `invalid{why: unknown}`, иначе код причины службы хоста — `read` и прочие;
  `path` — файл, который служба хоста назвала в отказе: каталог конфигов — её настройка, агенту он иначе не
  известен; `detail` — текст системы из отказа (у `read` — слово errno), не длиннее `DETAIL_MAX`; не названы —
  ключей нет); её молчание на старте (не на связи, занята, не уложилась, не тот класс)
  — не «не читается».

Места строк — по порядку замечаний сервера выпуска 4.2.
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.wiring import Remark
from awgbot.agent.peers._host import Host
from awgbot.agent.peers.alive import Liveness
from awgbot.agent.peers.lanes import Lanes

log = logging.getLogger("awgbot.agent.peers")

AUTOSTART_OFF: Final = "autostart_off"
SILENT: Final = "silent"
CONF_UNREADABLE: Final = "conf_unreadable"
AUTOSTART_OFF_RANK: Final = 10
SILENT_RANK: Final = 120
CONF_UNREADABLE_RANK: Final = 130
_QUIET: Final = frozenset({"unavailable", "timeout", "busy", "denied"})
ABSENT: Final = "absent"
DETAIL_MAX: Final = 64                   # как у кода причины: слово errno помещается, хвост вывода — обрезан


def remarks(*, lanes: Lanes, host: Host, liveness: Liveness) -> tuple[Remark, ...]:
    name = str(lanes.main().name)
    out: list[Remark] = []
    try:
        unit = host.iface_state(name)
        if unit.active and unit.file_state != "enabled":
            out.append(Remark(AUTOSTART_OFF, AUTOSTART_OFF_RANK,
                              {"iface": name, "state": unit.file_state or "not-found"}, about=name))
    except HostRefused as e:
        log.warning("замечания при запуске: автозагрузка интерфейса %s не прочитана: %s", name, e)
    if liveness.measure() is False:
        out.append(Remark(SILENT, SILENT_RANK, {"iface": name}, about=name))
    try:
        host.conf_peers(name)
    except HostRefused as e:
        if e.refusal.code in _QUIET:
            log.warning("замечания при запуске: конфиг интерфейса %s не проверен: %s", name, e)
        else:
            r = e.refusal
            data = {"iface": name, "why": ABSENT if (r.code, r.why) == ("invalid", "unknown") else r.why or r.code}
            if r.path:
                data["path"] = r.path
            if r.detail and data["why"] != ABSENT:
                data["detail"] = r.detail[:DETAIL_MAX]
            out.append(Remark(CONF_UNREADABLE, CONF_UNREADABLE_RANK, data, about=name))
    return tuple(out)


__all__ = ["AUTOSTART_OFF", "AUTOSTART_OFF_RANK", "CONF_UNREADABLE", "CONF_UNREADABLE_RANK", "SILENT", "SILENT_RANK",
           "remarks"]
