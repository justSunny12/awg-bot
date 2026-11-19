"""build.py — сборка модуля gw.rekey: смена ключей линка по приглашению сервера (только шлюз).

    rekey_join: Bind[gw_rekey_api.JoinSide] = Bind("gw.rekey.join")
    rekey = gw_rekey_build.build(base, host=gw_host.api, ask=gw_ask.api, channel=gw_channel.api, join=rekey_join)
    …
    rekey_join.put(gw_join_serves.JoinSide(join.api))
    gw_askers — (gw_rekey_serves.Asker(rekey.api), …); gw_parts — (…, gw_rekey_serves.Part(rekey.api), …)

Аргументы (договор сборки сверх общего вида):
- `host` — договор `gw.host`: `link_conf()` (стоящий конфиг линка с ключами: проверка приглашения, конфиг перехода,
  «какой конфиг живой» — по закрытому ключу), `link_switch(conf, joining)` (постановка конфига перехода и возврат
  прежнего; `joining` — переход после кода сопряжения, `auto = join`; отказ `busy` и временный отказ службы хоста —
  шаг повторяет такт), `link()` (факты последнего такта обвязки: `alive`, `handshake`, `at` — признак «линк мёртв»
  поиска), `issued_raise(at)` (после фиксации на новых ключах);
- `ask` — договор `gw.ask`: `asked("link")` — вопрос повис (в транзакции записи перехода), `closed("link", how)` —
  `answered` (ответ человека), `server` (отозван сервером или сменён без вопроса), `expired` (срок вышел);
- `channel` — договор `gw.channel`: `send("link_ack" | "link_done", …)` (сессии нет — не уходит: сервер повторит
  приглашение тем же номером), `queue_drop()` (ключи подключения командой: ответы прошлому серверу — прочь),
  `server().carries` (поле вопроса), `hold(True)` и сразу `hold(False)` — после переключения сессия на прежних
  ключах закрывается, новая попытка идёт сразу;
- `join` — место порта `api.JoinSide` (исполняет `gw/join/serves.py`): `open(box)` — конфиг новых ключей из ящика
  `link_next.box` сессии сопряжения; не поставлен или вернул `None` — отказ `link_ack declined{why: conf}`. Берётся
  при каждом приглашении, не при сборке.
Из `base`: ядро (ключи `st_gw_rekey`: `state`, `next`, `prev`), часы (сроки записи перехода — секунды эпохи по часам
ядра: переживают перезапуск; моменты `since`, метка выпуска), выпуск событий `events.EMITS`.

Модуль объявляет ядру такт `gw.rekey.step` (`Every(TICK_S)`, действует над хостом — `acts="host"`; перехода нет —
одно чтение записи) и шаг старта `gw.rekey.resume` (до подъёма сокета: тот же шаг сразу — перезапуск посреди
перехода продолжает отсчёт и поиск, не дожидаясь первого такта). Порты `gw.channel.Part` и `gw.ask.Asker`
исполняют `serves.Part`, `serves.Asker` — строятся только над `Api` этой сборки.

Порядок и правила, на которые опираются тесты:
- `link_next` с тем же номером: ждёт ответа — `asked`, согласие дано или переключение — `ready`, после отказа —
  `declined` без вопроса; другая смена посреди переключения или поиска — `declined{busy}`, кроме `auto = join`
  (вытесняет и снимает очередь ответов); проверка не прошла — `declined{conf, k}`; стоящий конфиг не прочитан
  (служба хоста не ответила) — ответа нет, сервер повторит;
- с вопросом: запись `asked` и `ask.asked("link")` одной транзакцией, затем `link_ack asked`; прежнее приглашение,
  которое человек видел, — событие «заменено»;
- `link_go`: фаза `switched` (с `pending`) записывается ДО `link_switch`; встал — `pending` снят, отсчёт `SWITCH_S`
  от конца постановки, переподключение; скрипт отказал — метка отказа, `link_ack declined{link_down | conf}`, событие
  «не поднялись» (с вопросом); занято — постановку повторяет такт, не встал за `SWITCH_S` — `declined{busy}`;
- такт: нет ответа сервера `SWITCH_S` — прежний конфиг и поиск (событие «не поднялись» — одно, при возврате);
  живой конфиг ни прежний, ни новый — переход снят молча;
- первое слово сервера в новой обычной сессии (`Part.opened`): живой конфиг новый — снять переход, событие «на новых
  ключах» (с вопросом), `issued_raise`, `link_done{ok, keys: new}`; прежний — снять, `link_done{ok: false, keys:
  old}`. Коммит снятия будит такт `gw.join.finish`.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.gw.ask import api as ask_api
from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.host import api as gwhost_api
from awgbot.agent.gw.rekey.api import Api, JoinSide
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
