"""build.py — сборка модуля gw.channel (только шлюз).

    gw_parts: Bind[tuple[gw_channel_needs.Part, ...]] = Bind("gw.channel.parts")
    channel = gw_channel_build.build(base, host=gw_host.api, updates=updates.api, parts=gw_parts)
    …
    gw_parts.put((lan_serves.Part(lan.api), own_serves.Part(own.api), svc_serves.Part(svc.api),
                  rekey_serves.Part(rekey.api), join_serves.Part(join.api),
                  cfg_serves.Part(cfg.api), keep_serves.Part(keep.api), upd_serves.Part(upd.api)))

Аргументы (договор сборки сверх общего вида):
- `host` — `gw.host.api.Api`: `link_conf()` (на каждую попытку: ключ подписи — из `PrivateKey` секции
  `[Interface]`, свой адрес линка — из её `Address`, первая запись IPv4 /30 → адрес сервера в /30; `None` — конфига
  линка нет), `link()` (свой адрес линка — только когда в конфиге его нет; «линк жив» — `Server.carries`), `env()` (порт
  канала `channel_port`; не прочитан или `None` — порт по умолчанию `wire.gwchan.link.DEFAULT_PORT`; такт `watch`
  перечитывает его, только когда сменился порт в выжимке обхода), `conf_seen()` (такт `watch`: есть ли конфиг
  линка — по штампу `contract` и отпечатку `link_print`: `""` — нет, `None` — не узнать; порт канала последнего обхода);
  `link_peer()` (адрес ядра и момент рукопожатия для `srv_ep` снимка перед отправкой);
- `updates` — `updates.api.Api`: `alive(reason="channel")` на первое подписанное слово сервера в каждой новой сессии;
- `parts` — место порта `needs.Part`: части кортежем в порядке слоёв; берётся при каждой новой сессии и при чтении порта (не при сборке). Слово, названное двумя частями, слово самого канала
  (`role`, `need_release`, `ask`, `pong`, `rst_done`) или слово стороны шлюза в `Part.words()` — `AssemblyError` в долгой
  задаче (попытка подключения не идёт);
- `transport` — шов соединения (`transport.Transport`: `connect(addr, port, timeout_s) -> Conn`, отказ — `OSError`;
  `Conn` — `readline(limit, timeout_s)` (`b""` — конец, `None` — за срок строки нет, длиннее `limit` —
  `transport.TooLong`), `write(data, timeout_s) -> bool`, `close()` — будит читающий поток, тот видит конец); не
  назван — TCP (`transport.Tcp`). Срок `readline` первой строки клиент сверяет по `monotonic` (транспорт в памяти
  вправе считать срок по тем же часам); дальше клиент читает без срока, до строки или конца;
- `monotonic` — монотонные часы: срок первой строки сервера (`envelope.FIRST_LINE_S`), «конфига линка нет с»
  (`model.LINK_GONE_S`); тестам — `FakeClock.monotonic`;
- `wait` — ожидание с побудкой (`wait(event, timeout_s) -> bool`: `True` — событие поставлено, `False` — срок вышел);
  не назван — `event.wait(timeout_s)`. Через него идут пауза между попытками подключения (событие — побудка цикла)
  и ожидания такта передачи копии: «все части ушли или ответ» (срок — `relay.LOOK_S`, взгляд на жизнь сессии) и ответ
сервера (`model.RELAY_WAIT_S`; событие — ответ или конец сессии). Тест
  подаёт своё: вернуть `False` сразу — «срок вышел», дождаться события — «разбудили»; запрошенные сроки — паузы
  `model.SESSION_PAUSES_S` со сдвигом;
- `jitter` — сдвиг паузы: `jitter(0.6, 1.4)` → множитель паузы (не назван — `random.uniform`); тесту — постоянный.
Из `base`: ядро (ключи состояния `st_gw_channel`: `server`, `queue`, `retry`), часы (момент `ts` конверта, `since`
сессии, моменты отказов и просьб о повторе, момент приёма передачи копии), события (`evt_gateway_copy_relay` — исход
передачи копии), просьбы планировщику (побудка такта `gw.channel.relay` приёмом передачи). Коммит модуля (транзакция под именем
`gw.channel`) — при каждом открытии обычной сессии и каждой просьбе сервера о снимке (`ask`): такт модуля выше с
`wake=("gw.channel",)` будится им (так `gw.mon` узнаёт, что пора положить свежий снимок).

Модуль объявляет ядру: долгую задачу `gw.channel.session` (`Task.run(stop)` — цикл подключения в своём потоке;
остановка — `stop.set()`: пауза будится, открытая сессия закрывается без дообработки прочитанного), такт
`gw.channel.watch` (`OnStart`, `wake=("gw.host",)`: первый запуск — на старте процесса, дальше — коммитом `gw.host`
и своим моментом: досчитать «конфига линка нет», шаг пробы жизни сервера) и такт
`gw.channel.relay` (`OnStart` и побудка приёмом передачи копии: ждёт её исхода синхронно, через шов `wait`; агент
останавливается — ход выходит, не решая, запись доведёт следующий старт).

Порядок вызовов порта `Part` в жизни сессии (договор для частей и тестов):
1. перед соединением — `port()` у частей по порядку (первый не `None` — порт этой сессии), затем `hello()` всех
   частей по порядку (поля сливаются в одно приветствие; исключение — попытка не идёт); отпечатки, которые словарь
   требует в каждом `hello` (`lists_hash`, `svc_hash`, `own_hash`), не названные ни одной частью, — пусто;
2. обычная сессия (первое слово сервера — `role` своей линии): `role` записан (коммит модуля) → отправка слов
   очереди → снимок целиком (если монитор его уже отдавал) → `opened(server)` каждой части по порядку, в потоке
   сессии; слова, отправленные частью из `opened`, уходят после очереди и снимка, в порядке вызовов;
3. сессия сопряжения (первое слово — `join_eph` в ответ на приветствие с полем `join`): `join_eph` — обработчику
   части, назвавшей его; `opened` не зовётся; отказ `join_refused` первым словом — обработчику и закрытие;
4. слова сервера — обработчикам `words()` (взятым на начале сессии) в потоке обработки по порядку прихода;
   исключение обработчика — строка журнала;
5. конец сессии (обычной или сопряжения): дообработка прочитанного, отправка поставленного, `State.online` — ложь,
   затем `closed()` каждой части по порядку. Соединение закрыл сервер — своя сторона закрыта до дообработки: слова,
   поставленные в ней в очередь `queue`, ждут следующей сессии; обрыв по решению шлюза (строка сверх предела,
   слово не принято конвертом) — ответы дообработки уходят в живой сокет, закрытие — после. У попытки, не открывшей сессию (нет связи, другая линия, чужая форма),
   `opened` и `closed` не зовутся.
Остановка подключений (`hold(True)`): живая сессия закрывается (конец сессии — как обычно), новых попыток нет до
`hold(False)` — тогда попытка сразу; то же ожидание без попыток — у клиента, погашенного долгим отсутствием конфига
линка (до его возврата). Передача копии: сессия кончилась, когда ушло не всё, — `cut`; всё ушло, ответа нет (срок
или конец сессии) — `no_answer`.
Повтор доставки (`retry_due`): поломки записи (`no_space`, `read_only`, `io`) — когда отказ стоит не меньше
`RETRY_AFTER_S` и с прошлой просьбы прошло столько же; `old_plumbing`, `no_helper` — без срока от отказа (часть
спрашивает, когда событие на шлюзе их сняло), не чаще `RETRY_AFTER_S`; первая просьба после перезапуска — сразу.
"""
from __future__ import annotations

import random
import threading
import time
from typing import Callable, Final

from awgbot.agent.gw.channel._ctx import WATCH_JOB, Ctx, Live, Wait
from awgbot.agent.gw.channel.api import Api
from awgbot.agent.gw.channel.needs import Part
from awgbot.agent.gw.channel.client import Client
from awgbot.agent.gw.channel.inbound import Inbound
from awgbot.agent.gw.channel.ops import Channel
from awgbot.agent.gw.channel.relay import JOB as RELAY_JOB
from awgbot.agent.gw.channel.relay import Relay
from awgbot.agent.gw.channel.store import MODULE, Store
from awgbot.agent.gw.channel.transport import Tcp, Transport
from awgbot.agent.gw.channel.watch import Watch
from awgbot.agent.gw.host import api as host_api
from awgbot.agent.kernel.sched import Job, OnStart, Task
from awgbot.agent.kernel.wiring import Base, Bind, Built
from awgbot.agent.updates import api as updates_api

NAME: Final = MODULE
SESSION_TASK: Final = "gw.channel.session"


def _event_wait(event: threading.Event, timeout_s: float) -> bool:
    return event.wait(timeout_s)


def build(base: Base, *, host: host_api.Api, updates: updates_api.Api, parts: Bind[tuple[Part, ...]],
          transport: Transport | None = None,
          monotonic: Callable[[], float] = time.monotonic, wait: Wait | None = None,
          jitter: Callable[[float, float], float] = random.uniform) -> Built[Api]:
    ctx = Ctx(clock=base.clock, store=Store(base.kernel, strict=base.strict, clock=base.clock),
              events=base.events, timer=base.timer, host=host, updates=updates, parts=parts, transport=transport if transport is not None else Tcp(),
              monotonic=monotonic, wait=wait if wait is not None else _event_wait, jitter=jitter, live=Live())
    relay = Relay(ctx)
    client = Client(ctx, Inbound(ctx, relay))
    watch = Watch(ctx)
    return Built[Api](NAME, Api, Channel(ctx, relay),
                      jobs=(Job(WATCH_JOB, OnStart(), watch.tick, wake=("gw.host",)),
                            Job(RELAY_JOB, OnStart(), relay.tick)),
                      tasks=(Task(SESSION_TASK, client.run),))


__all__ = ["NAME", "RELAY_JOB", "SESSION_TASK", "WATCH_JOB", "build"]
