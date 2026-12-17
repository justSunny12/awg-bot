"""build.py — сборка модуля gw.cfg (только шлюз): документ конфигурации сервера на шлюзе.

    cfg = gw_cfg_build.build(base, host=gw_host.api, join=gw_join.api, ask=gw_ask.api,
                             channel=gw_channel.api, identity=identity.api, mail=notify_mail.api,
                             settings_api=settings.api, telegram=channels_telegram.api)
    parts — (…, gw_cfg_serves.Part(cfg.api), …)               # порт `gw.channel.Part`, в порядке слоёв
    askers — (…, gw_cfg_serves.Asker(cfg.api), …)             # порт `gw.ask.Asker`
    join_past — (gw_cfg_serves.Past(cfg.api), …)              # порт `gw.join.Past`

Аргументы (договор сборки сверх общего вида) — договоры соседей, которые модуль зовёт:
- `host` — `gw.host.api.Api`: `link_conf()` (только при документе — стоящий линк: /30, свой адрес, ключи, которые
  документ менять не вправе), `plumbing()` — несекретные факты последнего такта: `lan_nets` (подсети интерфейса шлюза
  по умолчанию — правило `AllowedIPs`: пересечение с ними — отказ документа `link_allowed_ips`; `None` — эта часть
  правила мимо); отпечатки `link` и `uplink` снимка (`Plumbing.link_print`, `.uplink_print`) и строки юнита для
  отпечатка `env` даёт `prints` вызывающий (`gw.mon`), секретные конфиги ради снимка не читаются,
  `apply(env, link)` (транзакция env + link), `uplink_conf()`
  (стоящий аплинк для сравнения раздела; `None` — аплинка нет), `uplink()` (рукопожатие аплинка по последнему
  такту — окно «аплинк мёртв»), `uplink_put(up, fresh=…)` (документ и ответ человека — ждёт замок обвязки до 20 с,
  такт — `wait=0`), `uplink_keys_put(up)`, `uplink_recover()` (до сравнения раздела и в `tick`),
  `reassert("first_uplink")` (после первого аплинка шлюза, подключённого командой), `owed()` (такт: долг
  перевыставления снят — ответ, ждавший его, досказывается);

- `join` — `gw.join.api.Api`: `phase()` (шлюз в сопряжении — «бот на новом токене» не говорится), `fresh_uplink()`
  (первый аплинк молча; бот — после аплинка у шлюза без аплинка), `doc_applied()` (раздел `env` применён: документ
  встал на постоянных ключах; конфиг линка в нём едет, только если расходится со стоящим);
- `ask` — `gw.ask.api.Api`: `asked(section)` на каждый повисший вопрос (новый или с другим серверным отпечатком) и
  `closed(section, how)` при снятии — в транзакции модуля; `announce(again=True)` — действием после доставки;
- `channel` — `gw.channel.api.Api`: `queue("cfg_ack", …)` — ответ серверу (обязан дойти, по порядку);
- `identity` — `identity.api.Api`: `admin()` (стоящий описатель), `admin_put(привязки)` (принятый ответ `admin`);
- `mail` — `notify.mail.api.Api`: `secret()` (стоящий ящик), `put(draft)` и `check()` (ящик сервера), `forget()`
  («ящика нет») — раздел `mail`;
- `settings_api` — `settings.api.Api` (имя аргумента не `settings`: так стенд тестов зовёт словарь настроек
  модуля): `values(doc.WATCH_KEYS)` (стоящее: отпечаток снимка и сравнение раздела) и
  `fed_put(значения)` — раздел `watch` (ключи «от сервера» называет сборка роли: `settings.build(fed=…)`);
- `telegram` — `channels.telegram.api.Api`: `adapter()` (стоящий бот, `waiting`/`refused` — итог положенного токена),
  `probe(token)`, `adapter_lay(token)`;
- `monotonic` — монотонные часы окна «аплинк мёртв» (`model.UPLINK_DEAD_S`) и паузы аварийной постановки
  (`model.EMERGENCY_GAP_S`); тестам — `FakeClock.monotonic`.
Из `base`: ядро (ключи состояния `st_gw_cfg`: `doc`, `declined`, `pending`, `wait`, `token_note`; запись — в
транзакции под именем `gw.cfg`), часы (момент применённого документа), выпуск событий `events.EMITS`, настройка
`model.SERVER_NAME` (имя сервера для показа сильнее имени из документа).

Модуль объявляет ядру действие после доставки `gw.cfg.token_note_shown` (событие `evt_gateway_bot_token_switched`
показано новым ботом: отметка прочь, затем `ask.announce(again=True)`). Тактов, долгих задач и шагов старта нет:
`tick` зовёт такт монитора после своей транзакции. Порты нижних исполняет `serves.py` (`Part`, `Asker`, `Past`) —
только над `Api` этой сборки.

Что модуль делает (договор для тестов):
- слово `cfg` → проверка документа целиком (`check_conf.check_doc`, правило `AllowedIPs` стороны шлюза: без
  пересечений с `LAN_SUBNETS` документа и с подсетями интерфейса по умолчанию из `gw.host.plumbing()`) до
  первого действия; не прошёл — событие `evt_gateway_cfg_rejected{reason, section, key?}` и `cfg_ack` с
  `failed{"*": код}`, ничего не тронуто; стоящий линк не прочитан — `failed{"*": host}` с `retry`, без события;
- порядок разделов: имя сервера → env + link (`apply`; `retry`, `busy`, отказ службы хоста — ответ только с этим
  отказом и `retry`, без события и без остальных разделов) → почта → наблюдение → администратор → бот → аплинк; у шлюза, подключённого командой, без стоящего аплинка — бот после аплинка;
- почта — молча: ящик сервера вместо своего (вход проверяется), «ящика нет» снимает ящик шлюза; наблюдение — молча,
  `settings.fed_put` расходящегося, всё или ничего;
- «молча или вопрос» (`decide`): аплинк — заглушка (не задан) молча, совпало — применено, «оставить своё»
  по тому же отпечатку — `declined`, иначе вопрос; администратор — только вопросом (и при пустом стоящем); пока
  вопрос висит, раздел идёт в `cfg_ack.wait`; раздела в документе нет — вопрос снят (`closed(how=server)`);
- аплинк: ключи признания — молча (`uplink_keys_put`); первый аплинк шлюза, подключённого командой, — молча
  (`fresh`, затем `reassert("first_uplink")`); аплинк мёртв `UPLINK_DEAD_S` по своему наблюдению и конфиг того же
  устройства — аварийно; ключи признания при занятой обвязке — `failed{uplink: busy}` с `retry`; молчаливая
  постановка не встала (обвязка занята, скрипт не принял, не поднялся, откат не удался или отложен) — пояснение
  `uplink_busy` / `uplink_refused` / `uplink_reverted` / `uplink_revert_failed` / `uplink_revert_pending`, раздел
  ждёт как вопрос (`asked` заново), серверу `wait`;
- бот: отпечаток стоящего — памятка применённого раздела (`doc.bot`), пока адаптер включён, номер бота тот же и
  мессенджер не отверг положенный токен (`refused` — пусто); совпал — ничего; мессенджер отверг токен с тем же
  отпечатком — `bot_refused` без постановки; иначе `probe` (токен не принят или проба назвала другого бота, чем номер
  в токене, — `bot_refused`) и `adapter_lay` (без ожидания слова бота: мессенджер не ответил — раздел применён;
  не по форме — `bot_refused`, служба хоста — `host`); любой отказ раздела — пояснение `bot_failed`; `retry` у
  раздела нет никогда; адаптер выключен — отпечаток пуст; новый бот, о котором известно, что он
  другой, вне сопряжения — памятка `tell`, а после итога «принят» (`tick`) — отметка `token_note` и событие
  `evt_gateway_bot_token_switched` (второе не выпускается, пока отметка стоит);
- итог: `evt_gateway_cfg_applied{sections, notes}` — сменившиеся разделы, вместо `env` — сменившиеся строки юнита
  строчными именами (только если отказов нет; в порядке документа), и пояснения
  `{code, os?}`; только бот сменён (или документ довёл сопряжение) — итога нет; поколение документа (снимок, `gen`)
  — только когда отказов нет;
- `tick`: вопросы, потерявшие смысл после ручной правки, — сняты (`how=hand`); положенный токен с памяткой `tell`
  принят — событие о новом боте (выше), не принят — памятка прочь молча; `uplink_recover()` — исход событием
  (`evt_gateway_uplink_rolled_back`/`_rollback_failed`, вариант `interrupted`/`deferred`); вопрос об аплинке
  висит, аплинк мёртв, с прошлой аварийной попытки прошло `EMERGENCY_GAP_S`, памятки нет — `uplink_put(wait=0)`:
  встал — `evt_gateway_uplink_emergency_applied{same_device}` и по вопросу, перечитанному после постановки: тот же
  аплинк — вопрос снят, памятка «оставить своё» прочь, `cfg_ack` с `applied: [uplink]` на документ этого вопроса
  (номер и отпечаток — из перечитанного: пришёл новый документ с тем же аплинком — ответ ему); другой аплинк — вопрос
  нового остаётся, памятка и ответ не трогаются; вопроса уже нет (ответ человека, снятие) — памятка и ответ не
  трогаются; не встал — `evt_gateway_uplink_apply_failed` (варианты `refused`, `reverted`, `revert_failed` — и
  отложенный откат), вопрос висит;
- порт `gw.join.Past` (`serves.Past.forget`): новая команда подключения — вопросы всех трёх разделов сняты
  (`closed(how=server)`) в транзакции вызывающего; памятки «оставить своё» и памятка документа целы; вопросов нет —
  ни одной записи.
"""
from __future__ import annotations

import logging
import time
from typing import Callable, Final

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.gw.ask import api as ask_api
from awgbot.agent.gw.cfg import events as cfg_events
from awgbot.agent.gw.cfg.api import Api
from awgbot.agent.gw.cfg.ctx import Ctx
from awgbot.agent.gw.cfg.ops import Cfg
from awgbot.agent.gw.cfg.store import MODULE, Store
from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.host import api as host_api
from awgbot.agent.gw.join import api as join_api

from awgbot.agent.identity import api as identity_api
from awgbot.agent.kernel.wiring import Base, Built
from awgbot.agent.notify.mail import api as mail_api
from awgbot.agent.settings import api as settings_contract

log = logging.getLogger("awgbot.agent.gw.cfg")

NAME: Final = MODULE


def build(base: Base, *, host: host_api.Api, join: join_api.Api, ask: ask_api.Api,
          channel: channel_api.Api, identity: identity_api.Api, mail: mail_api.Api,
          settings_api: settings_contract.Api, telegram: telegram_api.Api, monotonic: Callable[[], float] = time.monotonic) -> Built[Api]:
    ctx = Ctx(store=Store(base.kernel, clock=base.clock, strict=base.strict), events=base.events, clock=base.clock,
              conf=base.conf, monotonic=monotonic, host=host, join=join, ask=ask, channel=channel,
              identity=identity, mail=mail, settings=settings_api, telegram=telegram)

    def shown() -> None:
        """Новый бот сказал о себе: отметка прочь, вопросы — заново ему (прежний, отозванный, их показывал)."""
        if ctx.store.token_note():
            with ctx.store.tx():
                ctx.store.token_note_put(False)
        ask.announce(again=True)

    return Built[Api](NAME, Api, Cfg(ctx), acks=cfg_events.acks(shown), once=cfg_events.ONCE)


__all__ = ["NAME", "build"]
