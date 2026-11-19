"""build.py — сборка модуля slots (только сервер AWG).

    slots_traffic: Bind[slots_api.Traffic] = Bind("slots.traffic")
    slots_policy: Bind[slots_api.Policy] = Bind("slots.policy")
    slots_filter: Bind[slots_api.Filter] = Bind("slots.filter")
    slots_releases: Bind[slots_api.Releases] = Bind("slots.releases")
    slots_sections: Bind[slots_api.Sections] = Bind("slots.sections")
    slots_riders: Bind[tuple[slots_api.Rider, ...]] = Bind("slots.riders")
    foreign_hello: Bind[slots_api.ForeignHello] = Bind("slots.foreign_hello")
    foreign_update: Bind[slots_api.ForeignUpdate] = Bind("slots.foreign_update")
    slots = slots_build.build(base, host=slots_core.Core(host), secrets=EnvFile(paths.agent / "secrets.env",
                              [s.key for s in slots_model.BOT_TOKENS]), identity=identity.api, mail=mail.api,
                              telegram=telegram.api, health=health.api, users=users.api, devices=devices.api,
                              peers=peers.api, resolver=resolver.api, configs=configs.api, traffic=slots_traffic,
                              policy=slots_policy, filter=slots_filter, releases=slots_releases,
                              sections=slots_sections, riders=slots_riders, foreign_hello=foreign_hello,
                              foreign_update=foreign_update, feeds_path=paths.data / "lan-feeds.json")
    …
    slots_traffic.put(routing_serves.Traffic(routing.api))
    slots_policy.put(routing_serves.Policy(routing.api))
    slots_filter.put(firewall_serves.Filter(firewall.api))
    slots_releases.put(updates_serves.Releases(updates.api))
    slots_sections.put(reserve_serves.Sections(reserve.api))
    slots_riders.put((updates_serves.Rider(updates.api), reserve_serves.Rider(reserve.api),
                      backups_serves.Rider(backups.api)))          # + исполнитель `u42` при переходном пакете
    # «если пакет есть»: foreign_hello.put(up.hello); foreign_update.put(up.update) — иначе оба не поставлены
    # исполнения портов нижних: devices.Lifecycle — slots_serves.Lifecycle(slots.api) (в перечне — после routing),
    #   devices.Reserved — slots_serves.Reserved(slots.api), configs.Lan — slots_serves.Lan(slots.api)

Аргументы (договор сборки сверх общего вида):
- `host` — сторона хоста (`_host.core.Core` над клиентом службы хоста; тестам — по протоколу `_host.Host`):
  `link.slot_*`, `route.lanmap_*`, занятость установки (`update.state().busy`);
- `secrets` — секреты модуля (`kernel.secretfile.EnvFile` над `agent/secrets.env` с именами `BOT_TOKENS`):
  токены ботов шлюзов `GW_BOT_TOKEN_<N>`;
- `identity` — администратор и его привязки (`admin`); `mail` — ящик (`secret`); `telegram` — адаптер бота сервера
  (`adapter`); `health` — номер загрузки хоста (`boot`); `users` — профиль администратора (`admin`); `devices` —
  записи устройств (`get`, `all`, `pair`, `wire`, `by_pubkey`, `admin_addresses`, `of_profile`, `add`,
  `gateway_put` — признак шлюза пишется в транзакции строки слота); `peers` — факты линков (`heads`, `show`,
  `params`, `ifaces`, `live_addrs`); `resolver` — резолверы пользователей и администратора; `configs` — собственный
  адрес, имя сервера, keepalive, конфиг устройства слота (`own_host`, `server_name`, `keepalive`, `of_gateway`);
- `traffic`, `policy`, `filter`, `releases`, `sections`, `riders` — места портов к верхним (`api.py`); в сборке
  сервера поставлены всегда, берутся при вызове (не при сборке);
- `foreign_hello`, `foreign_update` — места портов поставщика чужой формы: один поставщик или ни одного — не
  поставлены (сборка без переходного пакета), и поведение постоянное: приветствие чужой формы — молча, у карточки
  нет «обновить» (`update_start` — `failed{no_update}`);
- `monotonic` — монотонные часы (память пинга, срок первого слова соединения канала, пределы частоты
  соединений); тестам — свои (`FakeClock.monotonic`);
- `feeds_path` — файл фидов локальной сети (`/var/lib/awg-bot/lan-feeds.json`); не назван — фиды только в памяти;
- `names` — порт сети: разрешение собственного имени сервера в адрес IPv4 (подсказка адреса сервера шлюзом);
  не назван — системный резолвер из процесса агента с потолком 3 с (`_names.Dns()`); тестам — по протоколу
  `_names.Names` (`resolve(name) -> list[str]`, не ответил — `OSError`);
- `transport` — откуда слушатель канала берёт соединения (`channel.transport.Transport`); не назван — TCP на
  адресах линков (`channel.transport.Tcp`). Тест подаёт соединение своим транспортом: `listen(addr, port)` —
  слушатель с `accept(timeout_s)`, соединение — `channel.transport.Conn` (`local`, `peer`, `readline`, `write`,
  `close`; срок `readline` транспорт вправе считать своими часами — тестовый транспорт в памяти считает его
  по `monotonic` сборки); задачу `slots.channel` (`Built.tasks`) тест запускает сам — `run(stop)` в своём
  потоке (пример — докстрока `channel/__init__.py`).
Из `base`: ядро (таблица `store/schema.py`, состояние `st_slots`), часы, настройки `model.SETTINGS` (кроме
токенов — они в `secrets`), выпуск событий `events.EMITS`, роль.

Модуль объявляет ядру: такт `slots.links` (основа, `starts.py`) и такты и задачу канала (`ChannelPart.jobs`,
`tasks`: `slots.liveness`, `slots.deliver`, `slots.drift`, `slots.lanmap`, `slots.smb`, `slots.rekey_commit` —
переключение ключей по просьбе `Timer.after` из `base.timer`, задача `slots.channel`);
шаги старта `slots.rekey_boot`, `slots.links`, `slots.settle` (`starts.py`); отметку «один раз»
`slots.i1_none_told`; реакции на правку своих настроек (`CfgPart.reacts`). Исполнения портов нижних (`serves.py`)
строятся над `Built.api` этой сборки.

Части модуля. Исполнитель договора — `ops.Slots`: операции основы — свои, прочие отданы части её протоколом
(`_ports.py`). Часть — объект над общим контекстом (`_ctx.Ctx`), её ставит одна строка ниже (`parts.<часть> = …`);
тело части живёт в её подпакете.

| операции `Api` и шаги | часть | протокол (`_ports.py`) | подпакет |
|---|---|---|---|
| `list`, `get`, `can_add`, `base_link`, `by_device`, `prefer`, `label`, `remove`, `device_put`, `update_start`, `snapshot`, `trusted_addresses`, `channel_touch`; уход записи устройства, хвосты, такт `slots.links`, шаги старта | основа | — | `ops.py`, `_slot.py`, `_numbers.py`, `_tails.py`, `_remove.py`, `_bare.py`, `serves.py`, `starts.py` |
| `links`, `link`, `link_state`, `ping`, `fw_links`; `drop`, `tidy` | `parts.link` | `LinkPart` | `link/**` |
| `lan`, `lan_space`, `lan_twins`, `peers`, `peer_nets`, `lan_nets`, `lan_mode`; `ensure`, `tick` | `parts.lan` | `LanPart` | `lanmap/**` |
| `cfg`, `drift`, `channel_ports`, `old_uplink`; `settle`, `deliver`, `deliver_tick`, `drift_tick`, `words`, `reacts` | `parts.cfg` | `CfgPart`, `Words` | `cfg/**` |
| `smb`, `smb_tunnel`, `smb_tunnel_put`, `smb_sync`, `own_lists`, `keep`, `keep_block`, `keep_device_moved`, `feeds_put`, `feeds`; `srv_ep`, `removed`, `smb_tick`, `deliver`, `words` | `parts.gw` | `GwPart`, `Words` | `snapshot/`, `keep/`, `own/`, `svc/`, `smb/`, `feeds/`, `channel/srvep.py` |
| `joins`, `join`, `join_wait`, `join_command`, `join_peek`, `candidates`, `join_issue`, `join_code`, `join_cancel`; `forget`, `tick`, `pairing` | `parts.join` | `JoinPart`, `Pairing` | `join/**` |
| `rekey_state`, `rekey_slots`, `rekey`, `rekey_cancel`; `abort`, `boot`, `tick`, `i1_tick`, `words` | `parts.rekey` | `RekeyPart`, `Words` | `rekey/**` |
| `bot`, `token_slots`, `bot_put`, `bot_off`, `join_bot_put` | `parts.bot` | `BotPart` | `bot/**` |
| `channels`, `channel`, `channel_alive`, `say`; `send`, `role`, `drop`, `relisten`, `session_key`, `jobs`, `tasks` | `parts.channel` | `ChannelPart` | `channel/**`, `jobs.py` |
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
from awgbot.agent.notify.mail import api as mail_api
from awgbot.agent.peers import api as peers_api
from awgbot.agent.resolver import api as resolver_api
from awgbot.agent.slots import starts
from awgbot.agent.slots._ctx import Ctx, Parts
from awgbot.agent.slots._host import Host
from awgbot.agent.slots._names import Dns, Names
from awgbot.agent.slots.bot.part import Bot
from awgbot.agent.slots.cfg import Part as Cfg
from awgbot.agent.slots.join.part import Join
from awgbot.agent.slots.rekey.part import Rekey
from awgbot.agent.slots.channel import Part as Channel
from awgbot.agent.slots.channel.transport import Transport
from awgbot.agent.slots.snapshot import Part as Gw
from awgbot.agent.slots.api import (Api, Filter, ForeignHello, ForeignUpdate, Policy, Releases, Rider, Sections,
                                    Traffic)
from awgbot.agent.slots.events import ONCE
from awgbot.agent.slots.lanmap import Part as Lan
from awgbot.agent.slots.link import Part as Link
from awgbot.agent.slots.live import Live
from awgbot.agent.slots.ops import Slots
from awgbot.agent.slots.store import MODULE, Store
from awgbot.agent.users import api as users_api

NAME: Final = MODULE


def build(base: Base, *, host: Host, secrets: SecretFile, identity: identity_api.Api, mail: mail_api.Api,
          telegram: telegram_api.Api, health: health_api.Api, users: users_api.Api, devices: devices_api.Api,
          peers: peers_api.Ifaces, resolver: resolver_api.Api, configs: configs_api.Api, traffic: Bind[Traffic],
          policy: Bind[Policy], filter: Bind[Filter], releases: Bind[Releases], sections: Bind[Sections],
          riders: Bind[tuple[Rider, ...]], foreign_hello: Bind[ForeignHello], foreign_update: Bind[ForeignUpdate],
          monotonic: Callable[[], float] = time.monotonic, feeds_path: str | Path | None = None,
          transport: Transport | None = None, names: Names | None = None) -> Built[Api]:
    parts = Parts()
    ctx = Ctx(role=base.role, store=Store(base.kernel, strict=base.strict, clock=base.clock), live=Live(),
              clock=base.clock, conf=base.conf, events=base.events, secrets=secrets, host=host, identity=identity,
              mail=mail, telegram=telegram, health=health, users=users, devices=devices, peers=peers,
              resolver=resolver, configs=configs, traffic=traffic, policy=policy, filter=filter, releases=releases,
              sections=sections, riders=riders, foreign_hello=foreign_hello, foreign_update=foreign_update,
              monotonic=monotonic, timer=base.timer, feeds_path=None if feeds_path is None else Path(feeds_path),
              names=Dns() if names is None else names, parts=parts)
    # ── части: по одной строке ───────────────────────────────────────────────
    parts.link = Link(ctx)                         # link/**
    parts.lan = Lan(ctx)                           # lanmap/**
    parts.cfg = Cfg(ctx)                           # cfg/**
    parts.gw = Gw(ctx)                             # snapshot/, keep/, own/, svc/, smb/, feeds/, channel/srvep.py
    parts.join = Join(ctx)                         # join/**
    parts.rekey = Rekey(ctx)                       # rekey/**
    parts.bot = Bot(ctx)                           # bot/**
    parts.channel = Channel(ctx, transport)        # channel/**, jobs.py
    ops = Slots(ctx)
    return Built[Api](NAME, Api, ops,
                      jobs=(starts.links_job(ctx), *parts.channel.jobs()),
                      tasks=parts.channel.tasks(),
                      starts=starts.starts(ctx),
                      once=ONCE, setting_reacts=dict(parts.cfg.reacts()))


__all__ = ["NAME", "build"]
