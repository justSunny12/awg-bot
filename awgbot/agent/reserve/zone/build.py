"""build.py — сборка гостевой зоны (`zone`): `Zone` на хосте резерва и доля `routing.Spare` гостевого экземпляра.

    zone = reserve.zone.build.build(host, settings, telegram, configs, peers_st, state=…, events=…, peers=…,
                                    routing=…, channel=…, released=…, health=…, firewall=…)
    spare = reserve.zone.build.guest_spare(hosted, routing, idle, monotonic=…)

Аргументы и чем они привязываются — договор (`zone/api.py`, раздел «Сборка»). Ответ `build` исполняет `zone.api.Zone`,
`guest_spare` — `zone.api.GuestSpare`. Швы для тестов: `keypair() -> (закрытый, открытый)` (по умолчанию
`kernel.wgkeys.keypair`) и `rand(n) -> [0, n)` (по умолчанию `secrets.randbelow`) — ключи, порт и параметры протокола
новой стороны; `rnd() -> [0, 1)` у `guest_spare` (по умолчанию `random.random`) — сдвиг срока замера.

Что нужно знать сверх договора:
- `links_put`: сторона — интерфейс `awglink` (слот 1) / `awglinkN`, конфиг вида `link` одной `[Interface]`
  (`Address` — первый адрес /30 с `/30`, `ListenPort`, `PrivateKey`, `Jc`…`H4`) и одним `[Peer]` (`PublicKey`,
  `PresharedKey` шлюза, `AllowedIPs = 0.0.0.0/0`, `PersistentKeepalive` — `configs.keepalive()`); `link_put` — на
  каждую сторону перечня, в его порядке; сторона без слота в перечне — `link_del` (отказ — строка журнала); ответ — в
  порядке перечня; пустой перечень без сторон — `()` без `shell`; порт новой стороны — `PORT_LO + rand(PORT_HI -
  PORT_LO)` до `PORT_TRIES` попыток мимо занятых: портов других сторон, `st.ports` второй стороны и слушающих на хосте
  (`peers.heads()` — порты всех конфигов каталога AWG, `peers.ifaces()` — `port` и `declared`); не нашёлся —
  `links.NoFreePort`, отказ чтения `peers` или `link_put` — как есть (запись не меняется, слово не принято целиком);
- `sides()` — по возрастанию слота; `link_ports()` — порты сторон по возрастанию слота; запись не по форме —
  `FactsUnknown`;
- `link_rx(slot)` без стороны в записи — `None` без вызова хоста;
- `execute(op, key)`: исход каждого действия, кроме `ZoneLinksDrop`, запоминается в записи до ответа (последние 32
  ключа); `ZoneLinksDrop` снимает стороны и ключ целиком, его повтор сторон не находит и хост не зовёт;
  `ZoneGuestStart` — `fit(db_bytes)` (`guest_sizes`, `store_mount`, `guest_mem`), затем `guest_start`;
  `ZoneGuestPut(rep.bin)` — содержимое `released()`, нет — `zone_failed{end: refused, why: no_replica}` без вызова
  хоста; `ZoneGuestPut(tg_pool.json)` — `{"pool": [...]}` из `telegram.networks()` (`core` и `learned` без
  пересечений), `tg_take` — `b"1"`; `ZoneTools` — только пакеты, которых нет по `plan`, нечего ставить — `zone_ok` без
  вызова; тело `zone_failed`: отказ скрипта — `end` его (`refused`/`timeout`), `why` — код; отказ службы хоста —
  `end=host`, `code`, `why`, `detail`;
- `tools_install` — фоновый поток (вторая установка, пока идёт первая, не начинается); удачная — без события; срыв —
  `evt_reservePair_zone_tools_failed` с `reason` — код исполнителя (`pkg_install`, `timeout`) или отказа службы хоста
  (`why`, иначе `code`) и `os` — текст системы;
- `shell_ensure`: сторон нет — `False` без вызовов; `live()` не прочитана — `False`, ничего не поднимается;
  пространство есть — `True`; нет — `shell`, затем `firewall.sync()`;
- `fw_zone`: фаза `taking`/`serving` — порты клонов, veth `awggv-h`, второй адрес и сеть `zone_cidr` состояния
  (нет — настройки), `pool4` — блоки `netmap` состояния, `awggr-h` со вторым адресом `zone_rf_cidr`; `serving` — ещё
  порт вебхука и `tg_pool4` — сети `core` и `learned` Telegram без пересечений; `relay` — порты клонов и «адрес:порт»
  пересылки (при портах клонов); `fw_tg` — `awggx-h` с сетью `zone_tg_cidr`, когда `tg` и `out` не пуст;
- `clone_count`: клоны — `ifaces` состояния, пусто — `iface`; пир-зонд кворума — первый адрес `AllowedIPs` в блоке
  зондов (`common.probenet`).

`guest_spare`: несущий трафик меряется без метки (путь пользователей) по сроку `idle.monitor().idle_probe`, вне
его — меткой `1 << RF_SPARE_ID`, коротким замером, по сроку `routing.monitor().standby_probe`; оба — со сдвигом
± `SPARE_JITTER`.
"""
from __future__ import annotations

import random
import secrets
from typing import Callable

from awgbot.agent.kernel import wgkeys
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.state import State
from awgbot.agent.peers.api import Ifaces
from awgbot.agent.reserve._verdict import IdleProbe
from awgbot.agent.reserve.zone import api
from awgbot.agent.reserve.zone.links import Keypair, RandBelow
from awgbot.agent.reserve.zone.needs import (Channel, Configs, Firewall, Health, PeerSt, Released, Routing,
                                             SpareRouting, Telegram)
from awgbot.agent.reserve.zone.record import Store
from awgbot.agent.reserve.zone.spare import GuestSpareBody, Hosted
from awgbot.agent.reserve.zone.zone import ZoneBody


def build(host: api.ZoneHost, settings: Conf, telegram: Telegram, configs: Configs, peers_st: PeerSt, *,
          state: State, events: Emitter, peers: Ifaces, routing: Routing, channel: Channel, released: Released,
          health: Health, firewall: Firewall, keypair: Keypair = wgkeys.keypair,
          rand: RandBelow = secrets.randbelow) -> api.Zone:
    return ZoneBody(host, settings, telegram, configs, peers_st, store=Store(state), events=events, peers=peers,
                    routing=routing, channel=channel, released=released, health=health, firewall=firewall,
                    keypair=keypair, rand=rand)


def guest_spare(hosted: Hosted, routing: SpareRouting, idle: IdleProbe, *, monotonic: Callable[[], float],
                rnd: Callable[[], float] = random.random) -> api.GuestSpare:
    return GuestSpareBody(hosted, routing, idle, monotonic=monotonic, rnd=rnd)


__all__ = ["build", "guest_spare"]
