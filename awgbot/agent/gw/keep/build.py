"""build.py — сборка модуля gw.keep (только шлюз): копия настроек шлюза на сервере.

    keep = gw_keep_build.build(base, host=gw_host.api, ssh=gw_sshaccess.api, join=gw_join.api,
                               channel=gw_channel.api)
    parts — (…, gw_keep_serves.Part(keep.api), …)             # порт `gw.channel.Part`, в порядке слоёв

Аргументы (договор сборки сверх общего вида) — договоры соседей:
- `host` — `gw.host.api.Api`: `link()` (счёт месяца линка по последнему такту: `month`, `month_rx`, `month_tx`;
  месяца нет — счёт в блок не идёт), `month_merge(month, rx, tx)` (счёт из блока того же устройства — один раз на
  месяц решает `gw.host`), `reassert("keep_fw", throttled=…)` (SSH-доступ из копии записан; сразу — без окна,
  тактом — с окном);
- `ssh` — `gw.sshaccess.api.Api`: `saved()`, `saved_put(saved)` (проверка всех значений до первой записи; ответ —
  менялось ли);
- `join` — `gw.join.api.Api`: `first_start()` (отметка установщика — правило «чистая установка»), `phase()` (в
  сопряжении полей привета нет);
- `channel` — `gw.channel.api.Api`: `state().online`, `send("keep", блок)`;
- `jitter` — разброс срока счёта линка: `jitter(0.6, 1.4)` → множитель `model.TRAFFIC_EVERY_S` (не назван —
  `random.uniform`); тесту — постоянный.
Из `base`: ядро (ключи состояния `st_gw_keep`: `base`, `synced`, `acked`, `sent`, `fw_pending`), часы (момент блока `at`, срок счёта линка), выпуск событий `events.EMITS`.

Модуль объявляет ядру шаг старта `gw.keep.base` (до открытия диспетчера; в порядке слоёв — за шагом `gw.join.first_start`): отметка первого запуска
есть, мерила нет — записать мерило по стоящему блоку (так человек, правивший что-то до первой сессии, отличим от
чистой установки). Тактов у модуля нет: `tick` зовёт такт монитора после своей транзакции (правка SSH-доступа
пишет файл хоста, а не базу, — уходит серверу этим шагом). Порт нижнего исполняет `serves.Part` — только над `Api` этой
сборки.

Что модуль делает (договор для тестов):
- привет (`Part.hello`): `keep_hash` — отпечаток блока (`wire.gwchan.keep.print_`), `keep_new` — отметка первого
  запуска есть и блок ни разу не уходил и не применялся (агент обновлён, а не поставлен, — отметки нет: не новый);
  чистоту установки — блок тот, что при первом запуске (мерило `base` — шагом старта; отметка первого запуска
  появилась позже, в конце сопряжения, — первым приветом или тактом) — шлюз считает сам для `keep_back`; в
  сопряжении (фаза `pairing`, `accepted`,
  `linked`) и когда блок не собрался — полей нет; каждый привет сбрасывает «сервер ответил»;
- своё (`keep`) — только после ответа сервера в этой сессии (`keep_ok`, `keep_none`, `keep_back` с исходом
  «своё»): разошлось с подтверждённым (`acked`) или вырос счёт линка и прошёл срок (`TRAFFIC_EVERY_S` × разброс;
  новый месяц — сразу); `keep_none` (счёт месяца линка из него — `month_merge`) и итог `keep_back` — сразу; `keep_ok` пишет подтверждённый отпечаток;
- `keep_back` (вопросов нет — выбор «переносить ли» сделан на сервере): счёт линка того же устройства (`same`,
  `device`) — `month_merge`; блок совпал со своим — своё; блок этой машины (`same`) на поправленной здесь
  установке — не применяется, своё уходит серверу без события; блок этой машины на чистой установке и блок
  прежнего устройства (`device`, чистота не важна) — применяются молча, итог `evt_backup_gateway_settings_returned
  {groups, at?}` и своё серверу либо `…_not_returned{reason, os?}` (тогда своё не шлётся);
- применение: SSH-доступ (все значения проверяются до записи); отказ — ничего не записано; SSH-доступ сменился —
  `fw_pending` и `reassert("keep_fw")` сразу, не вышло — тактом с окном;
"""
from __future__ import annotations

import logging
import random
from typing import Callable, Final

from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.host import api as host_api
from awgbot.agent.gw.join import api as join_api
from awgbot.agent.gw.keep import block
from awgbot.agent.gw.keep import events as keep_events
from awgbot.agent.gw.keep.api import Api
from awgbot.agent.gw.keep.ctx import Ctx
from awgbot.agent.gw.keep.ops import Keep
from awgbot.agent.gw.keep.store import MODULE, Store
from awgbot.agent.gw.sshaccess import api as ssh_api
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.wiring import Base, Built, Start
from awgbot.agent.wire.gwchan import keep
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.gw.keep")

NAME: Final = MODULE
BASE_START: Final = "gw.keep.base"


def build(base: Base, *, host: host_api.Api, ssh: ssh_api.Api, join: join_api.Api, channel: channel_api.Api,
          jitter: Callable[[float, float], float] = random.uniform) -> Built[Api]:
    ctx = Ctx(store=Store(base.kernel, clock=base.clock, strict=base.strict), events=base.events, clock=base.clock,
              host=host, ssh=ssh, join=join, channel=channel, jitter=jitter)
    ops = Keep(ctx)

    def base_note() -> None:
        try:
            block.note_base(ctx, keep.print_(block.collect(ctx)))
        except (HostRefused, ApiError) as e:            # не собрался — мерило запишет первый привет или такт
            log.info("шлюз: мерило копии настроек при старте не записано: %s", e)

    return Built[Api](NAME, Api, ops, starts=(Start(BASE_START, base_note),), once=keep_events.ONCE)


__all__ = ["NAME", "build"]
