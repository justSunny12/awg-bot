"""build.py — сборка модуля gw.keep (только шлюз): копия настроек шлюза на сервере.

    keep = gw_keep_build.build(base, host=gw_host.api, kept=settings.api, ssh=gw_sshaccess.api,
                               mail=notify_mail.api, cfg=gw_cfg.api, join=gw_join.api, ask=gw_ask.api,
                               channel=gw_channel.api)
    parts — (…, gw_keep_serves.Part(keep.api), …)             # порт `gw.channel.Part`, в порядке слоёв
    askers — (…, gw_keep_serves.Asker(keep.api), …)           # порт `gw.ask.Asker`
    join_past — (…, gw_keep_serves.Past(keep.api))            # порт `gw.join.Past`

Аргументы (договор сборки сверх общего вида) — договоры соседей:
- `host` — `gw.host.api.Api`: `link()` (счёт месяца линка по последнему такту: `month`, `month_rx`, `month_tx`;
  месяца нет — счёт в блок не идёт), `month_merge(month, rx, tx)` (счёт из блока того же устройства — один раз на
  месяц решает `gw.host`), `reassert("keep_fw", throttled=…)` (SSH-доступ из копии записан; сразу — без окна,
  тактом — с окном);
- `kept` — `settings.api.Api` (имя аргумента не `settings`: так стенд тестов зовёт словарь настроек модуля): `kept()`
  (настройки с признаком `keep`, значения — словом JSON),
  `kept_put(items)` (запись из копии; частично записанное откатывает сам, `failed` — ключ отказа);
- `ssh` — `gw.sshaccess.api.Api`: `saved()`, `saved_put(saved)` (проверка всех значений до первой записи; ответ —
  менялось ли);
- `mail` — `notify.mail.api.Api`: `secret()`, `put(draft)`, `forget()` (откат ящика, которого до копии не было);
- `cfg` — `gw.cfg.api.Api`: `declined("mail")` (почта едет в блок только с памяткой «оставить своё»),
  `declined_put("mail", отпечаток)` (памятка из блока), `document().server_name` (имя сервера-источника в вопросе);
- `join` — `gw.join.api.Api`: `first_start()` (отметка установщика — правило «чистая установка»), `phase()` (в
  сопряжении полей привета нет);
- `ask` — `gw.ask.api.Api`: `asked(section)` при новом вопросе (другой вид снимает прежний — `gw.ask`),
  `closed(section, how)` при снятии — в транзакции модуля;
- `channel` — `gw.channel.api.Api`: `state().online`, `send("keep", блок)`;
- `jitter` — разброс срока счёта линка: `jitter(0.6, 1.4)` → множитель `model.TRAFFIC_EVERY_S` (не назван —
  `random.uniform`); тесту — постоянный.
Из `base`: ядро (ключи состояния `st_gw_keep`: `base`, `synced`, `acked`, `ask`, `answered`, `sent`,
`fw_pending`), часы (момент блока `at`, срок счёта линка), выпуск событий `events.EMITS`.

Модуль объявляет ядру такт `gw.keep.sync` (`OnDemand`, `wake=("health", "notify.mail", "gw.cfg")`; правка SSH-доступа пишет файл хоста, а не базу, — уходит серверу шагом
`keep.tick` после такта монитора;
тело — `tick`; коммит `gw.host` такт не будит: из `gw.host` блок берёт только счёт месяца линка и перевыставление
обвязки для SSH-доступа из копии — первое меняет только такт монитора, второе ждёт окна перевыставления, а монитор
после своей транзакции и так зовёт `tick`; иначе блок собирался бы дважды за такт монитора) и шаг старта
`gw.keep.base` (до открытия диспетчера; в порядке слоёв — за шагом `gw.join.first_start`): отметка первого запуска
есть, мерила нет — записать мерило по стоящему блоку (так человек, правивший что-то до первой сессии, отличим от
чистой установки). `tick` зовёт и такт монитора после своей транзакции,
и реакция `gw.mon` на свои ключи с `keep`. Порты нижних исполняет `serves.py` (`Part`, `Asker`, `Past`) — только над `Api`
этой сборки.

Что модуль делает (договор для тестов):
- привет (`Part.hello`): `keep_hash` — отпечаток блока (`wire.gwchan.keep.print_`), `keep_new` — отметка первого
  запуска есть и блок ни разу не уходил и не применялся (агент обновлён, а не поставлен, — отметки нет: не новый),
  `keep_fresh` — к тому же блок тот, что при первом запуске (мерило `base` — шагом старта; отметка первого запуска
  появилась позже, в конце сопряжения, — первым приветом или тактом); в сопряжении (фаза `pairing`, `accepted`,
  `linked`) и когда блок не собрался — полей нет; каждый привет сбрасывает «сервер ответил»;
- своё (`keep`) — только после ответа сервера в этой сессии (`keep_ok`, `keep_none`, `keep_back` с исходом
  «своё») и не пока висит вопрос: разошлось с подтверждённым (`acked`) или вырос счёт линка и прошёл срок
  (`TRAFFIC_EVERY_S` × разброс; новый месяц — сразу); `keep_none` и итог `keep_back` — сразу; ответ человека на
  вопрос — сразу, если сервер в этой сессии уже ответил на привет (в том числе `keep_back`, повесившим вопрос), иначе —
  после ответа в следующей;
- `keep_ok` и `keep_none` снимают висящий вопрос (`closed(how=server)`); `keep_ok` пишет подтверждённый отпечаток;
- `keep_back`: счёт линка того же устройства (`same`, `device`) — `month_merge`; блок совпал со своим — своё;
  тот же блок этой машины на чистой установке — применяется молча, итог `evt_backup_gateway_settings_returned
  {groups, at?}` либо `…_not_returned{reason, os?}` (тогда своё не шлётся); на этот блок уже ответили — своё;
  иначе вопрос `keep_dev` (другое устройство) / `keep_same` (эта машина,
  правленая установка): тот же блок и вид — молча обновлён, без нового события;
- применение: SSH-доступ → ящик → настройки → памятка почты; отказ на шаге — записанное до него возвращено, вопрос
  остаётся (ответ человека — `failed{why: keep_not_applied}`); SSH-доступ сменился — `fw_pending` и
  `reassert("keep_fw")` сразу, не вышло — тактом с окном;
- порт `gw.join.Past` (`serves.Past.forget`): новая команда подключения снимает вопрос о блоке прежнего сервера —
  событие «снят» с `how = server` в транзакции вызывающего; вопроса нет — ничего не пишется;
- секреты блока (пароль ящика) — только в ключе `ask` (секрет реестра) и в слове `keep`; в событиях и отказах их нет.
"""
from __future__ import annotations

import logging
import random
from typing import Callable, Final

from awgbot.agent.gw.ask import api as ask_api
from awgbot.agent.gw.cfg import api as cfg_api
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
from awgbot.agent.kernel.sched import Job, OnDemand
from awgbot.agent.kernel.wiring import Base, Built, Start
from awgbot.agent.notify.mail import api as mail_api
from awgbot.agent.settings import api as settings_api
from awgbot.agent.wire.gwchan import keep
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.gw.keep")

NAME: Final = MODULE
SYNC_JOB: Final = "gw.keep.sync"
BASE_START: Final = "gw.keep.base"
WAKE: Final = ("health", "notify.mail", "gw.cfg")


def build(base: Base, *, host: host_api.Api, kept: settings_api.Api, ssh: ssh_api.Api, mail: mail_api.Api,
          cfg: cfg_api.Api, join: join_api.Api, ask: ask_api.Api, channel: channel_api.Api,
          jitter: Callable[[float, float], float] = random.uniform) -> Built[Api]:
    ctx = Ctx(store=Store(base.kernel, clock=base.clock, strict=base.strict), events=base.events, clock=base.clock,
              host=host, kept=kept, ssh=ssh, mail=mail, cfg=cfg, join=join, ask=ask, channel=channel,
              jitter=jitter)
    ops = Keep(ctx)

    def sync() -> Moment | None:
        ops.tick()
        return None

    def base_note() -> None:
        try:
            block.note_base(ctx, keep.print_(block.collect(ctx)))
        except (HostRefused, ApiError) as e:            # не собрался — мерило запишет первый привет или такт
            log.info("шлюз: мерило копии настроек при старте не записано: %s", e)

    return Built[Api](NAME, Api, ops, jobs=(Job(SYNC_JOB, OnDemand(), sync, wake=WAKE),),
                      starts=(Start(BASE_START, base_note),), once=keep_events.ONCE)


__all__ = ["NAME", "SYNC_JOB", "WAKE", "build"]
