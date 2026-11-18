"""build.py — сборка модуля zone: гостевая зона резерва, процесс открытия резерва, зонды кворума.

Что сборка берёт из `Base`: хост (программы, файлы хоста и закладки в каталоги гостя),
реестр заданий (подъём клона — заданием `zone`, пакеты зоны — `apt`), множитель сроков
`scale` (ожидание идущего подъёма перед снятием зоны и общий срок операции зондов — в его
масштабе), пути:
- `paths.scripts` — каталог скрипта зоны (нет — режимы скрипта и процесс открытия
  `unavailable{why: scripts}`; зондам кворума скрипт не нужен), его родитель — рабочий
  каталог процесса открытия;
- `paths.zone_ns`, `paths.quo_ns` — пространства зоны и зондов;
- `paths.state` — каталог состояния службы хоста: в его `zone/links` — стороны постоянных
  линков слотов, в `zone/quorum` — конфиги зондов роли сервера (у роли шлюза — свой каталог);
  `None` — каталог состояния установки по умолчанию;
- `paths.open_dir` — вход процесса открытия (каталог в памяти рядом с сокетом);
- `paths.awg_bot` — установщик поставки (команда процесса открытия);
- `paths.agent_data`, `paths.agent_conf`, `paths.bot_conf` — каталоги частей для песочницы
  процесса открытия (пакет и журнал второй стороны — на чтение, секреты агента и каталог бота
  — закрыты).

Сверх `Base`: размеры гостя (`zone.guest_sizes`) — занятым местом файлов в каталогах гостя без
следования ссылкам; эти чтения хост даёт, если исполняет протокол `state.GuestFs` (`used_in`,
`head_in`), иначе `guest_sizes` отвечает `failed{why: read}`. Пользователь гостевого
экземпляра ищется по имени при каждом вызове (его заводит скрипт зоны). Шагов жизни нет:
зона живёт в ядре и systemd, её состояние пишет скрипт. В сборку гостевой зоны модуль не
входит (гостевой экземпляр операций зоны не исполняет).
"""
from __future__ import annotations

from awgbot.core.os.base import Base, Built, Paths
from awgbot.core.zone import api
from awgbot.core.zone._res import LINKS, QUO_GATEWAY, QUO_SERVER
from awgbot.core.zone.guestunit import GuestUnit, guest_ids
from awgbot.core.zone.links import Links
from awgbot.core.zone.opener import Opener
from awgbot.core.zone.ops import Zone
from awgbot.core.zone.quo.probe import Probes
from awgbot.core.zone.script import ZoneScript
from awgbot.core.zone.state import GuestFs, Reads


def build(base: Base) -> Built:
    p = base.paths
    state = str(p.state if p.state is not None else Paths.state).rstrip("/")
    links = f"{state}/{LINKS}"
    script = ZoneScript(base.host, scripts=p.scripts, zone=p.zone_ns, links=links)
    reads = Reads(base.host, script, zone=p.zone_ns, fs=base.host if isinstance(base.host, GuestFs) else None)
    guest = GuestUnit(base.host, ids=lambda: guest_ids())          # имя модуля — в момент вызова
    zone = Zone(base.host, base.jobs, script=script, reads=reads,
                links=Links(base.host, zone=p.zone_ns, links=links, clones=reads.clones), guest=guest,
                opener=Opener(base.host, scripts=p.scripts, awg_bot=p.awg_bot, open_dir=p.open_dir,
                              agent_data=p.agent_data, agent_conf=p.agent_conf, bot_conf=p.bot_conf, ids=guest.ids),
                probes=Probes(base.host, p.quo_ns, scale=base.scale),
                quo_dirs={"server": f"{state}/zone/{QUO_SERVER}", "gateway": QUO_GATEWAY}, scale=base.scale)
    return Built("zone", api.Api, zone)
