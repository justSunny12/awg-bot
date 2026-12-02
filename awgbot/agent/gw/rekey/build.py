"""build.py — сборка модуля gw.rekey: смена ключей линка по приглашению сервера (только шлюз).

    rekey_join: Bind[gw_rekey_needs.JoinSide] = Bind("gw.rekey.join")
    rekey = gw_rekey_build.build(base, host=gw_host.api, ask=gw_ask.api, channel=gw_channel.api, join=rekey_join)
    …
    rekey_join.put(gw_join_serves.JoinSide(join.api))
    gw_askers — (gw_rekey_serves.Asker(rekey.api), …); gw_parts — (…, gw_rekey_serves.Part(rekey.api), …)

Аргументы (договор сборки сверх общего вида):
- `host` — договор `gw.host`: `link_conf()` (стоящий конфиг линка с ключами: проверка приглашения, конфиг перехода,
  «какой конфиг живой» — по закрытому ключу; в поиске и в ожидании ответа сервера — не чаще шага замера
  `DEAD_STEP_S` и прямо перед постановкой своего конфига), `link_switch(conf, joining)` (постановка конфига перехода
  и возврат прежнего; `joining` — переход после кода сопряжения, `auto = join`; отказ `busy`, временный отказ службы
  хоста и `retry{unknown}` (исход неизвестен) — шаг повторяет такт; `failed` — сначала сверка живого конфига),
  `link_peer()` (пир линка у ядра сейчас — замер поиска: `alive` — жив ли линк по порогу `gw.host`
  `app.gateway.handshake_max_age`, тому же, что у монитора; своей копии порога модуль не держит; `None` — интерфейса
  линка нет или пир не один: замер «мёртв»; отказ — не узнать, замера нет), `issued_raise(at)` (после фиксации на
  новых ключах);
- `ask` — договор `gw.ask`: `asked("link")` — вопрос повис (в транзакции записи перехода), `closed("link", how)` —
  `answered` (ответ человека), `server` (отозван сервером или сменён без вопроса), `expired` (срок вышел);
- `channel` — договор `gw.channel`: `send("link_ack" | "link_done", …)` (сессии нет — не уходит: сервер повторит
  приглашение тем же номером), `server().carries` (поле вопроса), `reconnect()` — после переключения сессия на
  прежних ключах закрывается, новая попытка идёт сразу (остановку подключений не трогает); очередь ответов модуль
  не трогает;
- `join` — место порта `needs.JoinSide` (исполняет `gw/join/serves.py`): `open(box)` — конфиг новых ключей из ящика
  `link_next.box` сессии сопряжения; не поставлен или вернул `None` — отказ `link_ack declined{why: conf}`. Берётся
  при каждом приглашении, не при сборке; `fixed()` — переход после кода закреплён на новых ключах (в транзакции
  снятия перехода).
Из `base`: ядро (ключи `st_gw_rekey`: `state`, `next`, `prev`), часы (сроки записи перехода — секунды эпохи по часам
ядра: переживают перезапуск; моменты `since`, метка выпуска), выпуск событий `events.EMITS`.

Модуль объявляет ядру такт `gw.rekey.step` (`Every(TICK_S)`, действует над хостом — `acts="host"`; перехода нет —
одно чтение записи) и шаг старта `gw.rekey.resume` (до подъёма сокета: тот же шаг сразу — перезапуск посреди
перехода продолжает отсчёт и поиск, не дожидаясь первого такта). Порты `gw.channel.Part` и `gw.ask.Asker`
исполняют `serves.Part`, `serves.Asker` — строятся только над `Api` этой сборки.

Порядок и правила, на которые опираются тесты:
- `link_next` с тем же номером: ждёт ответа — `asked`, согласие дано или переключение — `ready`, после отказа —
  `declined` без вопроса; другая смена посреди переключения или поиска — `declined{busy}`, кроме `auto = join`
  (вытесняет); проверка не прошла — `declined{conf, k}`; стоящий конфиг не прочитан (служба хоста не ответила) —
  ответа нет, сервер повторит;
- с вопросом: запись `asked` и `ask.asked("link")` одной транзакцией, затем `link_ack asked`; прежнее приглашение,
  которое человек видел, — событие «заменено»;
- `link_go`: стоящий конфиг не прочитан из-за временного отказа службы хоста (`kernel.host.later`) — ничего не
  тронуто, переход остаётся `ready` без события и без ответа (сервер повторит `link_go` или отзовёт); фаза
  `switched` (с `pending`) записывается ДО `link_switch`; встал — `pending` снят, отсчёт `SWITCH_S` от конца
  постановки, переподключение; `failed` — живой конфиг новый — как «встал» (запись для возврата цела), не узнать —
  повтор тактом, прежний — метка отказа, `link_ack declined{link_down | conf}`, событие «не поднялись» (с вопросом);
  занято или исход неизвестен — постановку повторяет такт, сначала сверив живой конфиг (стоит новый — второй раз не
  ставится);
- такт: нет ответа сервера `SWITCH_S` — прежний конфиг и поиск (событие «не поднялись» — одно, при возврате);
  постановка не завершилась за `SWITCH_S` от `link_go` (в том числе после перезапуска агента) — новый заново не
  ставится: живой конфиг прежний — `declined{busy}`, новый или не узнать — прежний конфиг и поиск; в поиске — живое
  рукопожатие (`link_peer`) не чаще `DEAD_STEP_S`, второй конфиг — после двух «мёртвых» замеров подряд и не раньше
  срока шага; момент замера в запись перехода не пишется (сутки поиска без перемен — ни одной записи в базу); живой
  конфиг ни прежний, ни новый — переход снят молча; вопрос и согласие без `link_go` — `ASKED_KEEP_S`, метка отказа —
  `DECLINED_KEEP_S`;
- `busy()` — фазы `ready`, `switched`, `back`;
- первое слово сервера в новой обычной сессии (`Part.opened`): живой конфиг новый — снять переход (переход после
  кода сопряжения — в той же транзакции `join.fixed()`), событие «на новых ключах» (с вопросом),
  `issued_raise`, `link_done{ok, keys: new}`; прежний — снять, `link_done{ok: false, keys: old}`. Коммит (владельцы
  `gw.rekey` и `gw.join`) будит такт `gw.join.finish`.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.gw.ask import api as ask_api
from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.host import api as gwhost_api
from awgbot.agent.gw.rekey.api import Api
from awgbot.agent.gw.rekey.needs import JoinSide
from awgbot.agent.gw.rekey.ctx import Ctx
from awgbot.agent.gw.rekey.model import TICK_S
from awgbot.agent.gw.rekey.ops import GwRekey
from awgbot.agent.gw.rekey.store import MODULE, Store
from awgbot.agent.kernel.sched import Every, Job
from awgbot.agent.kernel.wiring import Base, Bind, Built, Start

NAME: Final = MODULE
STEP_JOB: Final = "gw.rekey.step"
RESUME: Final = "gw.rekey.resume"


def build(base: Base, *, host: gwhost_api.Api, ask: ask_api.Api, channel: channel_api.Api,
          join: Bind[JoinSide]) -> Built[Api]:
    ctx = Ctx(store=Store(base.kernel, clock=base.clock, strict=base.strict), host=host, ask=ask, channel=channel,
              join=join, clock=base.clock, events=base.events)
    ops = GwRekey(ctx)

    def tick() -> None:
        ops.step()

    return Built[Api](NAME, Api, ops, jobs=(Job(STEP_JOB, Every(TICK_S), tick, acts="host"),),
                      starts=(Start(RESUME, ops.step),))


__all__ = ["NAME", "RESUME", "STEP_JOB", "build"]
