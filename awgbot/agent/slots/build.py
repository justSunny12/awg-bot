"""build.py — сборка модуля slots (только сервер AWG; как его собирает роль — `roles/server.py`).

Места своих портов (`traffic`, `policy`, `filter`, `releases`, `riders`) исполняют `routing`, `firewall`, `updates`
и `backups`; исполнения портов нижних (`serves.py`): `devices.Lifecycle` — `Lifecycle` (в перечне — перед
`routing`), `devices.Reserved` — `Reserved`, `configs.Lan` — `Lan`.

Аргументы (договор сборки сверх общего вида):
- `host` — сторона хоста (`_host.core.Core` над клиентом службы хоста; тестам — по протоколу `_host.Host`):
  `link.slot_*`, `route.lanmap_*`, занятость установки (`update.state().busy`);
- `secrets` — секреты модуля (`kernel.secretfile.EnvFile` над `PATH_IN_PART` каталога частей с именами
  `BOT_TOKENS` и `JOIN_BOT_TOKENS`): токены ботов шлюзов `GW_BOT_TOKEN_<N>` и токены, введённые к заявкам
  сопряжения до кода, `GW_JOIN_BOT_TOKEN_<N>`;
- `identity` — администратор и его привязки (`admin`); `mail` — ящик (`secret`); `eventq` — очередь событий сервера:
  уведомления шлюза ложатся в неё (`adopt`), снятие слота снимает ждущие его (`forget`); `settings_api` — договор `settings`
  (имя аргумента не `settings`: так стенд тестов зовёт словарь настроек модуля): действующие значения настроек
  сервера и пояс показа для раздела наблюдения документа шлюзу (`values`, `zone`); `telegram` — адаптер бота сервера
  (`adapter`); `health` — номер загрузки хоста (`boot`); `users` — профиль администратора (`admin`); `devices` —
  записи устройств (`get`, `all`, `pair`, `wire`, `by_pubkey`, `admin_addresses`, `of_profile`, `add`,
  `gateway_put` — признак шлюза пишется в транзакции строки слота); `peers` — факты линков (`heads`, `show`,
  `params`, `ifaces`, `live_addrs`); `resolver` — резолверы пользователей и администратора; `configs` — собственный
  адрес, имя сервера, keepalive, конфиг устройства слота (`own_host`, `server_name`, `keepalive`, `of_gateway`);
- `traffic`, `policy`, `filter`, `releases`, `riders` — места портов к верхним (`api.py`); в сборке
  сервера поставлены всегда, берутся при вызове (не при сборке);
- `monotonic` — монотонные часы (память пинга, срок первого слова соединения канала, пределы частоты
  соединений); тестам — свои (`FakeClock.monotonic`);
- `feeds_path` — файл фидов локальной сети (`FEEDS` в каталоге данных агента: `/var/lib/awg-bot/lan-feeds.json`);
  без умолчания: без файла фиды живут только в памяти и пропадают с перезапуском агента до нового слова шлюзов;
- `names` — порт сети: разрешение собственного имени сервера в адрес IPv4 (подсказка адреса сервера шлюзом);
  без умолчания — сеть наружу называет сборка роли: системный резолвер из процесса агента с потолком 3 с
  (`_net.Dns()`); тестам — по протоколу `_net.Names` (`resolve(name) -> list[str]`, не ответил — `OSError`);
- `transport` — откуда слушатель канала берёт соединения (`channel.transport.Transport`); без умолчания, как и
  `names`: сборка роли называет TCP на адресах линков (`channel.transport.Tcp()`). Тест подаёт соединение своим транспортом: `listen(addr, port)` —
  слушатель с `accept(timeout_s)`, соединение — `channel.transport.Conn` (`local`, `peer`, `readline`, `write`,
  `close`; срок `readline` транспорт вправе считать своими часами — тестовый транспорт в памяти считает его
  по `monotonic` сборки); задачу `slots.channel` (`Built.tasks`) тест запускает сам — `run(stop)` в своём
  потоке (пример — докстрока `channel/__init__.py`).
Из `base`: ядро (таблица `store/schema.py`, состояние `st_slots`), часы, настройки `model.SETTINGS` (кроме
токенов — они в `secrets`), выпуск событий `events.EMITS`, роль.

Модуль объявляет ядру: такт `slots.links` (основа, `starts.py`) и такты и задачу канала (`ChannelPart.jobs`,
`tasks`: `slots.liveness`, `slots.deliver`, `slots.drift`, `slots.lanmap`, `slots.smb`, `slots.rekey_commit` —
переключение ключей по просьбе `Timer.after` из `base.timer`, задача `slots.channel`);
шаги старта `slots.rekey_boot`, `slots.links`, `slots.settle` (`starts.py`); шаги слияния восстанавливаемой копии
фаз `first` и `main` (`_merge.py`); отметку «один раз»
`slots.i1_none_told`; реакции на правку своих настроек (`CfgPart.reacts`). Исполнения портов нижних (`serves.py`)
строятся над `Built.api` этой сборки.

Части модуля. Исполнитель договора — `ops.Slots`: операции основы — свои, прочие отданы части её протоколом
(`_ports.py`; части сопряжения — `_ports_join.py`). Часть — объект над общим контекстом (`_ctx.Ctx`), её ставит одна строка ниже (`parts.<часть> = …`);
тело части живёт в её подпакете.

| операции `Api` и шаги | часть | протокол (`_ports.py`, `_ports_join.py`) | подпакет |
|---|---|---|---|
| `list`, `get`, `can_add`, `base_link`, `base_link_put`, `by_device`, `label`, `remove`, `device_put`, `snapshot`, `trusted_addresses`, `channel_touch`; уход записи устройства, хвосты, такт `slots.links`, шаги старта | основа | — | `ops.py`, `_slot.py`, `_numbers.py`, `_tails.py`, `_remove.py`, `_bare.py`, `serves.py`, `starts.py` |
| `links`, `link`, `link_state`, `ping`, `fw_links`; `drop`, `tidy` | `parts.link` | `LinkPart` | `link/**` |
| `lan`, `lan_space`, `lan_twins`, `peers`, `peer_nets`, `lan_nets`, `lan_mode`; `ensure`, `tick`, `slot_twins`, `peer_lan_nets`, `transit` | `parts.lan` | `LanPart` | `lanmap/**` |
| `cfg`, `drift`, `channel_ports`, `old_uplink`; `settle`, `deliver`, `deliver_tick`, `drift_tick`, `words`, `reacts` | `parts.cfg` | `CfgPart`, `Words` | `cfg/**` |
| `smb`, `smb_tunnel`, `smb_sync`, `own_lists`, `keep`, `keep_block`, `keep_device_moved`, `feeds_put`, `feeds`; `srv_ep`, `removed`, `smb_tick`, `deliver`, `words` | `parts.gw` | `GwPart`, `Words` | `snapshot/**` |
| `joins`, `join`, `join_wait`, `join_command`, `join_peek`, `candidates`, `join_issue`, `join_code`, `join_cancel`; `forget`, `tick`, `pairing` | `parts.join` | `JoinPart`, `Pairing` | `join/**` |
| `rekey_state`, `rekey_slots`, `rekey`, `rekey_cancel`; `abort`, `boot`, `tick`, `i1_tick`, `words` | `parts.rekey` | `RekeyPart`, `Words` | `rekey/**` |
| `bot`, `token_slots`, `bot_put`, `join_bot_put` | `parts.bot` | `BotPart` | `bot/**` |
| `channels`, `channel`, `channel_alive`, `say`; `send`, `role`, `drop`, `relisten`, `session_key`, `jobs`, `tasks` | `parts.channel` | `ChannelPart` | `channel/**`, `jobs.py` |
| — (слово `note`: уведомления шлюза в очередь сервера) | `parts.notes` | `Words` | `notes/**` |
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Callable, Final

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.configs import api as configs_api
from awgbot.agent.devices import api as devices_api
from awgbot.agent.health import api as health_api
from awgbot.agent.identity import api as identity_api
from awgbot.agent.kernel.secretfile import SecretFile
from awgbot.agent.kernel.wiring import Base, Bind, Built
from awgbot.agent.notify.eventq import api as eventq_api
from awgbot.agent.notify.mail import api as mail_api
from awgbot.agent.settings import api as settings_contract
from awgbot.agent.peers import api as peers_api
from awgbot.agent.resolver import api as resolver_api
from awgbot.agent.slots import _merge, starts
from awgbot.agent.slots._ctx import Ctx, Parts
from awgbot.agent.slots._host import Host
from awgbot.agent.slots._net import Names
from awgbot.agent.slots.bot.part import Bot
from awgbot.agent.slots.cfg import Part as Cfg
from awgbot.agent.slots.join.part import Join
from awgbot.agent.slots.rekey.part import Rekey
from awgbot.agent.slots.channel import Part as Channel
from awgbot.agent.slots.channel.transport import Transport
from awgbot.agent.slots.snapshot import Part as Gw
from awgbot.agent.slots.api import Api
from awgbot.agent.slots.needs import Filter, Policy, Releases, Rider, Traffic
from awgbot.agent.slots.events import ONCE
from awgbot.agent.slots.lanmap import Part as Lan
from awgbot.agent.slots.link import Part as Link
from awgbot.agent.slots.notes import Notes
from awgbot.agent.slots.live import Live
from awgbot.agent.slots.ops import Slots
from awgbot.agent.slots.store import MODULE, Store
from awgbot.agent.users import api as users_api

NAME: Final = MODULE
# имя файла фидов в каталоге данных агента: путь собирает сборка роли из своего каталога данных
FEEDS: Final = "lan-feeds.json"


def build(base: Base, *, host: Host, secrets: SecretFile, identity: identity_api.Api, mail: mail_api.Api,
          eventq: eventq_api.Api, settings_api: settings_contract.Api, telegram: telegram_api.Api, health: health_api.Api,
          users: users_api.Api, devices: devices_api.Api, peers: peers_api.Ifaces, resolver: resolver_api.Api, configs: configs_api.Api, traffic: Bind[Traffic],
          policy: Bind[Policy], filter: Bind[Filter], releases: Bind[Releases],
          riders: Bind[tuple[Rider, ...]], feeds_path: str | Path, transport: Transport, names: Names,
          monotonic: Callable[[], float] = time.monotonic) -> Built[Api]:
    parts = Parts()
    ctx = Ctx(role=base.role, store=Store(base.kernel, strict=base.strict, clock=base.clock), live=Live(),
              clock=base.clock, conf=base.conf, events=base.events, secrets=secrets, host=host, identity=identity,
              mail=mail, eventq=eventq, settings=settings_api, telegram=telegram, health=health, users=users, devices=devices,
              peers=peers,
              resolver=resolver, configs=configs, traffic=traffic, policy=policy, filter=filter, releases=releases,
              riders=riders, monotonic=monotonic,
              timer=base.timer, feeds_path=Path(feeds_path),
              names=names, parts=parts)
    # ── части: по одной строке ───────────────────────────────────────────────
    parts.link = Link(ctx)                         # link/**
    parts.lan = Lan(ctx)                           # lanmap/**
    parts.cfg = Cfg(ctx)                           # cfg/**
    parts.gw = Gw(ctx)                             # snapshot/**
    parts.join = Join(ctx)                         # join/**
    parts.rekey = Rekey(ctx)                       # rekey/**
    parts.bot = Bot(ctx)                           # bot/**
    parts.channel = Channel(ctx, transport)        # channel/**, jobs.py
    parts.notes = Notes(ctx)                       # notes/**
    ops = Slots(ctx)
    return Built[Api](NAME, Api, ops,
                      jobs=(starts.links_job(ctx), *parts.channel.jobs()),
                      tasks=parts.channel.tasks(),
                      starts=starts.starts(ctx),
                      once=ONCE, setting_reacts=dict(parts.cfg.reacts()),
                      merge={"first": lambda m: _merge.early(ctx, m), "main": lambda m: _merge.step(ctx, m)})


__all__ = ["NAME", "build"]
