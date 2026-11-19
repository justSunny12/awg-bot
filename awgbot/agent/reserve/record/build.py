"""build.py — сборка тела DNS-записи имени пользователей (`record`); подписи и порядок — раздел «Сборка» `api.py`.

    record = reserve.record.build.build(engine, state, configs, session, slots, names, http, resolve,
                                        kernel=…, pair=…, clock=…, monotonic=…)
    reserve.record.build.bind(engine, record)          # исполнитель действий `DnsPut`, `DnsProbe`, `OwnIp`

Чем привязан каждый аргумент:
- `engine: fsm.engine.Engine` — события автомату `record` (`send`), проекции `RecordView` («идёт шаг записи» —
  `step` не пуст), `LeadView` (ограждён — `fenced` не `None`), `JrnView` (следую — `role == "following"`), своя
  строка `row("record")` (из `RecordData` — последняя проба `probed` и последний успешный резолв своего адреса
  `own`). Автомат `record` (таблицу, проекцию, хранилище) тело не регистрирует — это делает тот, кто собирает
  автоматы, и он же зовёт `bind` один раз на движок;
- `state: kernel.state.State` таблицы `st_reserve` — ключ `rsv_dns` (секрет, форма — `record/store.py`);
- `configs` — `server_host()` (имя записи: адрес сервера для пользователей; адрес вместо имени — записи нет) и
  `own_host()` (собственный адрес — свой адрес для записи);
- `session` — `peer_st()`: `host` второй стороны (её адрес для записи) и `you` (где она видит этот сервер);
- `slots` — `list()`, `channel(slot)`: `online` и `srv_ep` (адрес, по которому шлюз достучался до сервера);
- `names: common.dnsauth.Names` — чтение у авторитетного сервера `read` (итог значением вызова; 3 с на запрос,
  10 с на поход; сеть — его швом `dnsauth.Net`);
- `http: record.api.Http` — запросы провайдерам (настоящий — `record.net.NetHttp`, только IPv4);
- `resolve: record.api.Resolve` — системный резолвер (настоящий — `record.net.SystemResolve`), 3 с;
- `kernel: kernel.db.Kernel` — транзакции (`tx(immediate=True, owner="reserve")`): ключ и событие автомату одной
  фиксацией, правка ключа «прочитал — изменил — записал» под замком записи;
- `pair: pair.store.api.PairStore` — `peer().host` (адрес второго сервера, когда её `st` ещё нет);
- `clock: kernel.clock.Clock` — моменты итога проверки и пробы;
- `monotonic` — монотонные часы: память своего адреса (`OWN_IP_TTL_S`, `OWN_IP_RETRY_S`), «пора ли» такта надзора,
  срок вызова провайдера (`PROVIDER_BUDGET_S`). Шва случайности телу не нужно: сдвиг такта надзора — у расписания.

Что нужно знать сверх договора:
- чтения (`name`, `provider`, `facts`, `envelope`, `apply_s`, `own_ip`, `peer_ip`) базу не пишут; `own_ip`,
  `peer_ip` ходят к системному резолверу (память своего адреса — процесса: новая сборка резолвит заново);
- `own_ip`: адрес IPv4 вместо имени — как есть; резолв не удался — прежний из памяти, затем `RecordData.own` того же
  имени; исход `Call(OwnIp)` — только итог резолва (`ip = None`, если отдан прежний: прежний — уже в строке);
- `peer_ip`: `st.host` второй стороны, нет — `peer().host`; имя — системным резолвером; не IPv4 — `None`;
- `provider_put`: код не из перечня — `RecordRefused("provider", "unknown_provider")`; тот же провайдер — токен
  остаётся, итог проверки — прочь; ключ и `button:dns_set_provider{ProviderSet}` — одной фиксацией;
- `token_put`: сначала форма (`token_form`), затем шаг записи (`busy`); провайдер не DynDNS2 — пишется только токен
  (логин и сервер прежние), `TokenSet.has_login = False`; DynDNS2 — токен (пароль), логин, сервер, `True`;
- `envelope`: конверт — только при «автоматической» записи (провайдер не «вручную» и токен задан) и имени;
- `check`: имени нет — `DnsCheck(ok=False, at="")` без сети и без записи; иначе запись у авторитетного сервера:
  не прочитана — `at="authoritative"` с кодом чтения, записи нет — `no_record`; затем (не «вручную»)
  `provider.check` — отказ `at="provider"` с кодом провайдера; настройка годна, но A-записей несколько —
  `many_records`, TTL выше `TTL_WARN_S` — `ttl_high` (`at="authoritative"`); итог (`DnsChecked` с тем же кодом,
  адресами и TTL авторитетного сервера) пишется в ключ, если настройку за время проверки не сменили;
- `back`: порядок отказов — `fenced`, `following`, `own_addr`, `proved` (последняя проба из строки автомата без
  отказа чтения с одним адресом, он не свой и среди свежих `st.you` второй стороны и `srv_ep` шлюзов на связи), имени
  нет — `provider{not_supported}`; правка у провайдера — синхронно, отказ — `provider` с кодом и текстом системы
  (события нет); принята — событие `button:record_return` (тело `None`) своей транзакцией;
- `watch_tick`: `WatchTick(due)` шлётся каждым тактом; `due` — с прошлого «пора» прошло не меньше 60 % `WATCH_S`
  по монотонным часам (первый такт после сборки — «пора»);
- `execute`: память исходов — поле `done` ключа `rsv_dns` (последние 16 ключей), исход записывается до ответа и
  переживает перезапуск и новую сборку; `DnsPut` без имени — `refused{not_supported}`; провайдер «вручную» —
  `refused{not_supported}`; без токена у провайдера с API — `refused{token}` без запроса; `DnsProbe` без имени —
  `fault = "bad_name"`; сбой самого тела (не отказ провайдера) — исключение: движок повторит действие;
- `bind`: исполнитель получает от движка действие `Call(op)` и отдаёт `record.execute(op, key)`;
- конструктор провайдера по коду — `record.dnsapi.make(code, http=…, auth=…, monotonic=…)`, срок доставки правки
  провайдера — `record.dnsapi.apply_s(code)` (`Record.apply_s` — у нынешнего провайдера).
"""
from __future__ import annotations

from typing import Callable

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.agent.reserve.fsm.engine import Engine
from awgbot.agent.reserve.fsm.table import Call, Event
from awgbot.agent.reserve.record import api
from awgbot.agent.reserve.record.addr import Addrs
from awgbot.agent.reserve.record.body import RecordBody
from awgbot.agent.reserve.record.model import DnsProbe, DnsPut, OwnIp
from awgbot.agent.reserve.record.needs import Configs, PairStore, Session, Slots
from awgbot.agent.reserve.record.parts import Parts
from awgbot.agent.reserve.record.store import Store
from awgbot.agent.reserve.record.table_model import OwnSeen
from awgbot.common.dnsauth import Names


def build(engine: Engine, state: State, configs: Configs, session: Session, slots: Slots, names: Names,
          http: api.Http, resolve: api.Resolve, *, kernel: Kernel, pair: PairStore, clock: Clock,
          monotonic: Callable[[], float]) -> api.Record:
    parts = Parts(kernel=kernel, engine=engine, store=Store(state), configs=configs, names=names, http=http,
                  clock=clock, monotonic=monotonic)

    def last_own() -> OwnSeen | None:
        return parts.data().own

    return RecordBody(parts, Addrs(configs, session, pair, slots, resolve, monotonic=monotonic, last=last_own))


def bind(engine: Engine, record: api.Record) -> None:
    """Исполнитель действий `Call(DnsPut | DnsProbe | OwnIp)` автомата `record` — `record.execute` (один раз на
    движок; второй — ошибка сборки движка)."""

    def run(effect: object, key: str) -> Event:
        op = effect.op if isinstance(effect, Call) else effect   # движок отдаёт действие целиком — `Call(op)`
        if not isinstance(op, (DnsPut, DnsProbe, OwnIp)):
            raise TypeError(f"действие {type(op).__name__} — не автомата record")
        return record.execute(op, key)

    for kind in (DnsPut, DnsProbe, OwnIp):
        engine.executor(kind, run)


__all__ = ["bind", "build"]
