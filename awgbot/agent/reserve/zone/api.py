"""api.py — внутренний договор гостевой зоны на хосте резерва (`zone`): `Zone`, сторона хоста `ZoneHost`, доля
порта `routing.Spare` в сборке гостя `GuestSpare`.

Зона живёт на хосте резерва под службой хоста (`core/zone`): что поднимать и когда, решают автоматы (`in` — приём,
`pair` — удаление пары), зона исполняет их действия типами (`Host(op=ZoneServe(…))` и прочие из `model.py`) и
отвечает исходом-событием тому же автомату (`effect:zone_ok`, `effect:zone_failed`). Стороны постоянных линков
шлюзов основы в зоне — по слову основы `slots` (её шлюзы: открытый ключ и общий ключ на слот): свои ключи и порт
стороны, /30 из `reserve.rsv_cidrs` (зона — первый адрес, шлюз — второй), параметры протокола; конфиг — службе хоста
(`zone.link_put`, 0600), параметры — ключ `rsv_guest_links` (секрет), ответ — `slots_ok`. Ключи шлюзов называет
вторая сторона, а идут они строками в конфиг — не по форме ключа AWG — сторона пропускается.

Не занимается: процессом открытия (`take/_host`: `zone.open_*`, `webhook_cert`), зондами кворума (`quorum/_host`),
решением, разрешён ли гостю РФ-доступ через шлюзы этого сервера (правило согласия — `rfpeer.rf_via`), правилами
маршрутизации хоста (`routing`), таблицей файервола (`firewall` по разделам `fw_zone`, `fw_tg`, `link_ports`).

Зовут: автомат `in` (действия зоны, `state`, `fit`), автомат `pair` (`ZoneWipe`, `ZoneLinksDrop` при удалении пары),
`pair/compat` (`lack` — направление «к себе»), сессия (слово `slots` → `links_put`, ответ `slots_ok`; `sides` —
повтор), `ops` (`ready_put` → `ZoneTools` недостающих пакетов; `zone_drop`), `reserve/serves.py` (`firewall.Sections`:
`fw_zone`, `fw_tg`, `link_ports`; `routing.Spare` у гостя — `GuestSpare`), такт `reserve.slow` (`shell_ensure`), живость
шлюзов основы для бота резерва (`link_rx`).

Сборка (`build.py` подпакета): `build(host, settings, telegram, configs, peers_st, *, state, events, peers, routing,
channel, released, health, firewall)` — `host: ZoneHost` (сторона хоста подпакета над `core/zone/api.py` и
`job.wait`; отказ — `kernel.host.HostRefused`); `settings: kernel.conf.Conf` (только свои: `reserve.zone_cidr`,
`zone_rf_cidr`, `zone_tg_cidr`, `zone_pool`, `rsv_cidrs` — на каждый вызов); `telegram` (`networks()` — сети Telegram:
пул вебхука гостю и `tg_pool.json`, раздел `ZoneTg`); `configs` (`own_host` — адрес сторон зоны для шлюзов основы,
`keepalive`); `peers_st() -> St | None` — последнее `st` второй стороны (её порты AWG: клоны займут их у хоста);
`state: kernel.state.State` таблицы `st_reserve` (ключ `rsv_guest_links` — стороны и исходы действий); `events` —
очередь событий ядра (`evt_reservePair_zone_tools_failed`); `peers: peers.api.Ifaces` (`heads()`, `ifaces()` — порты,
которые слушает хост: новая сторона берёт порт мимо них); `routing: zone.needs.Routing` (`table()` — таблица
РФ-доступа подсетям зоны); `channel: zone.needs.Channel` (`channel_port()` — порт гостевого канала); `released() ->
bytes | None` — снимок, принятый словом `released` и ждущий у приёма (содержимое `ZoneGuestPut(rep.bin)`); `health`
(`memory()` — доступная память, `lack`); `firewall` (`sync()` — после подъёма оболочки заново). Гостевая сборка
`Zone` не собирает (у службы хоста гостя операций зоны нет); её доля — `guest_spare(hosted, routing, idle, *,
monotonic)`: `hosted() -> HostedState | None` — последнее состояние от бота резерва, `routing: zone.needs.SpareRouting`
(`probe_via` — замер, `monitor().standby_probe` — срок замера ждущего), `idle: reserve._verdict.IdleProbe` (срок
замера несущего трафик), `monotonic` — монотонные часы сроков замера.
"""
from __future__ import annotations

from typing import Protocol, Sequence

from awgbot.agent.firewall.model import Zone as FwZone
from awgbot.agent.firewall.model import ZoneTg
from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.zone.model import CloneCount, Shortage, ZoneAct
from awgbot.agent.routing.api import Spare
from awgbot.agent.wire.pair.words import ZoneAsk, ZoneSide
from awgbot.core.iface.model import PeerState
from awgbot.core.link.model import Conf
from awgbot.core.zone.model import GuestFile, GuestRead, GuestSizes, Plan, Relay, Tool, ZoneLive, ZoneNets, ZoneState
from awgbot.proto.types import Bytes, IfName, Port


class ZoneHost(Protocol):
    """Сторона хоста подпакета: операции `core.zone` (вход и отказы — договор службы хоста). Отказ службы хоста —
    `kernel.host.HostRefused`: «не узнать» — не «зоны нет». Исход исполнителя скриптовых действий: прошло — ответ
    — коды предупреждений; отказ скрипта или снятие по сроку — `ZoneRefused(end, why, detail)`. Подъём пакетов зоны —
    заданием, итог — ожиданием `job.wait` до `core.zone.model.TOOLS_S` внутри стороны хоста."""

    def plan(self, nets: ZoneNets) -> Plan: ...

    def state(self) -> ZoneState: ...

    def live(self, nets: ZoneNets) -> ZoneLive: ...

    def iface_show(self, iface: IfName) -> tuple[PeerState, ...]: ...

    def guest_sizes(self) -> GuestSizes: ...

    def guest_get(self, name: GuestRead) -> bytes: ...

    def guest_put(self, name: GuestFile, data: bytes) -> None: ...

    def guest_start(self) -> None: ...

    def guest_stop(self) -> None: ...

    def guest_active(self) -> bool: ...

    def guest_mem(self, nets: ZoneNets, memory_mb: int) -> tuple[str, ...]: ...

    def link_put(self, iface: IfName, conf: Conf) -> bool: ...

    def link_del(self, iface: IfName) -> bool: ...

    def shell(self, nets: ZoneNets, channel_port: Port) -> tuple[str, ...]: ...

    def store_mount(self, nets: ZoneNets, size_mb: int) -> tuple[str, ...]: ...

    def serve(self, nets: ZoneNets, webhook_port: Port | None) -> tuple[str, ...]: ...

    def relay(self, nets: ZoneNets, to: Relay) -> tuple[str, ...]: ...

    def relay_flush(self, nets: ZoneNets) -> tuple[str, ...]: ...

    def teardown(self, nets: ZoneNets) -> tuple[str, ...]: ...

    def wipe(self, nets: ZoneNets) -> tuple[str, ...]: ...

    def install_tools(self, names: tuple[Tool, ...]) -> tuple[str, ...]: ...


class Zone(Protocol):
    # ── чтения ───────────────────────────────────────────────────────────────
    def nets(self) -> ZoneNets:
        """Подсети veth зоны, пул NETMAP и таблица РФ-доступа — из настроек на каждый вызов (скрипт зоны и агент не
        расходятся при смене умолчаний); пул не IPv4 или не разобран — умолчание, строка журнала один раз на
        значение."""

    def plan(self) -> Plan | None:
        """Что хост даёт зоне до подъёма; `None` — план не прочитан (служба хоста отказала): не «зоне нечего дать»."""

    def lack(self, db_bytes: Bytes) -> Shortage | None:
        """Чего не хватает, чтобы принять пользователей второго сервера с базой `db_bytes`: план не прочитан, нет
        dnsmasq или Python, нет свободного порта вебхука, памяти меньше `core.zone.model.guest_need_mb(db_bytes)`
        (доступная — `health.memory()` целыми МБ; не узнать — памятью не отказывает). Причины плана — раньше памяти.
        `None` — хватает."""

    def state(self) -> ZoneState | None:
        """Состояние зоны, записанное её скриптом (без программ); `None` — файл есть, а не прочитан («не узнать» — не
        «зоны нет»; зоны не поднимали — `phase = ""`)."""

    def live(self) -> ZoneLive | None:
        """Зона со слов ядра и systemd сейчас; `None` — служба хоста не ответила."""

    def guest_db(self, extra: int = 0) -> Bytes:
        """Больший из размеров базы, с которой стартует гость: база в хранилище, база снимка `rep.bin`, `extra`
        (реплика, которую кладут сейчас). Не прочитано — `extra`."""

    def fit(self, db_bytes: int = 0) -> int:
        """Перед стартом гостя: хранилище (`store_mb`) и потолок памяти юнита (`guest_memory_mb`) по базе
        `guest_db(db_bytes)`. Сбой — строка журнала, 0 (прежний потолок остаётся); иначе — потолок, МБ."""

    # ── стороны линков шлюзов основы ─────────────────────────────────────────
    def links_put(self, asks: Sequence[ZoneAsk]) -> tuple[ZoneSide, ...]:
        """Слово `slots` основы — полный перечень: сторона на каждый слот 1…253 с ключами по форме (новая — свои
        ключи, порт из `[PORT_LO, PORT_HI)` мимо занятых — портов других сторон, портов AWG второй стороны и портов,
        которые слушает хост, — не больше `PORT_TRIES` попыток, не нашёлся — слово не принято целиком; /30,
        параметры протокола; прежняя — те же), конфиг —
        `link_put`; слота нет в перечне — сторона снимается (`link_del`; интерфейса нет — не отказ). Параметры —
        `rsv_guest_links` одной записью. Стороны есть — оболочка зоны поднимается (`shell`; отказ — строка журнала),
        разделы файервола сменились — вызывающий зовёт `firewall.sync()` после коммита. Ответ — тело `slots_ok`
        (сторона: открытый ключ, адрес сторон зоны, порт, /30, порт гостевого канала, параметры)."""

    def sides(self) -> tuple[ZoneSide, ...]:
        """Нынешние стороны — то же тело `slots_ok` без изменений."""

    def side_psk(self, slot: int) -> str | None:
        """Общий ключ (PSK) стороны слота — из него гостевой канал считает ключ подписи слов шлюза основы
        (`wire.pair.guest.guest_key`). Секрет: в ответы, события и журнал не идёт. Стороны нет — `None`."""

    def link_rx(self, slot: int) -> int | None:
        """Счётчик приёма стороны зоны слота (сумма по пирам, со слов ядра в пространстве зоны) — живость шлюза основы
        для бота резерва; `None` — стороны нет или служба хоста не ответила (не «ноль»: ноль читался бы тишиной)."""

    def clone_count(self) -> CloneCount | None:
        """Счётчики пользователей по клонам зоны суммой (интерфейсы клонов — `ifaces` состояния зоны, пусто —
        `iface`; счётчики — со слов ядра; пир-зонд кворума — первый адрес `AllowedIPs` в блоке зондов
        `common.probenet`, не в счёт) — итогам трафика через второй сервер (`move.Traffic.in_tick`). `None` — клонов
        нет, служба хоста не ответила или хоть один клон не прочитан: половина суммы посчиталась бы приростом, «не
        прочитан» нулём не становится."""

    def tools_missing(self) -> tuple[Tool, ...]:
        """Пакеты зоны, которых нет на хосте (по плану); план не прочитан — пусто (не «всё есть»: ставить нечего
        называть)."""

    def tools_install(self, names: tuple[Tool, ...]) -> None:
        """Поставить пакеты в фоне (включение «Готов быть резервом»): задание службы хоста, итог — долгой задачей
        модуля до `TOOLS_S`; срыв — событие `evt_reservePair_zone_tools_failed`. Ответ — сразу."""

    def shell_ensure(self) -> bool:
        """Оболочка зоны есть, пока есть стороны линков (после перезагрузки хоста пространства нет — поднять заново);
        пары или сторон нет — `False`."""

    # ── разделы таблицы файервола (`firewall.Sections.extra`) ────────────────
    def fw_zone(self) -> FwZone | None:
        """Зона в своей фазе (порты клонов, veth, пул — блоки NETMAP состояния зоны, порт вебхука и пул Telegram —
        сети `core` и `learned` без пересечений, РФ-veth, пересылка хвоста); фазы нет — `None`.
        Состояние зоны не прочиталось — `firewall.api.FactsUnknown` (таблица не собирается, принятая остаётся)."""

    def fw_tg(self) -> ZoneTg | None:
        """Выход шлюзов основы из зоны в Telegram (veth стоит и сети Telegram известны); нет — `None`. Не прочиталось —
        `FactsUnknown`."""

    def link_ports(self) -> tuple[Port, ...]:
        """Порты сторон линков шлюзов основы у хоста резерва (UDP-сокет у хоста)."""

    # ── действия автоматов ───────────────────────────────────────────────────
    def execute(self, op: ZoneAct, key: str) -> Event:
        """Исполнитель `Host(op=ZoneAct)` (ключ идемпотентности — `key`): вызов стороны хоста с подсетями `nets()`.
        Исход — событие тому же автомату: `effect:zone_ok{ZoneDone}` (с предупреждениями исполнителя) либо
        `effect:zone_failed{ZoneFailed}` (отказ исполнителя или службы хоста кодами; текст системы — отдельно).
        `ZoneGuestStart` — сначала `fit`; `ZoneGuestPut(rep.bin)` — снимок, принятый словом `released`;
        `ZoneTools` — только недостающие пакеты, итог задания — до `TOOLS_S`; `ZoneLinksDrop` — стороны и
        `rsv_guest_links` прочь. Повтор того же ключа — в том числе после пересборки над той же базой (движок повторяет
        действия после перезапуска) — отдаёт прежний исход без второго вызова службы хоста; исход ложится в базу до
        ответа. Окно «служба хоста ответила — исход ещё не записан» (перезапуск ровно в нём) повторяет вызов: скрипты
        зоны сходятся к одному состоянию, второй вызов того же действия его не ломает."""


class GuestSpare(Spare, Protocol):
    """Доля порта `routing.Spare` в сборке гостевого экземпляра (в сборке сервера — `rfpeer`): запасной слот
    `RF_SPARE_ID` «шлюзы резерва» с линком `RF_SPARE_IF` (veth РФ-трафика; `via` — адрес хоста в /30 `rf_cidr`), пока
    бот резерва его разрешает (`HostedState.rf_via`); в порядке кандидатов — последний; не липкий: слот основы с тремя
    хорошими замерами подряд забирает трафик (`yields`). Замер — `routing.probe_via` через таблицу запасного:
    несущий трафик — по сроку зондов активного, вне его — по редкому сроку со сдвигом `SPARE_JITTER`; между
    замерами — последний вердикт. `absent()` и `pair()` у гостя — `None`."""


__all__ = ["GuestSpare", "Zone", "ZoneHost"]
