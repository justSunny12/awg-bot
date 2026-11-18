"""api.py — договор модуля route: VPN-транзит — маркировка, политика маршрутизации,
списки доменов резолвера, адреса локальных сетей в туннеле, зонды наружу, факты обвязки,
развёртывание обвязки заданием.

Команды — правки образа таблицы транзита: служба хоста держит образ целиком и после
каждой правки приводит к нему ядро одной операцией. Ответ действия — изменился ли
образ; образ тот же — хост не трогается. Выбор активного шлюза, живость и состав
наборов — у агента (`agent/routing`); раскладка адресов в туннеле — `agent/slots`.

Классы: все операции — `agent`; `state` — ещё и `cli` (чтение при остановленном агенте).
В сборке службы хоста для зоны (`core/guest.py`) — всё, кроме `default_route`,
`default_devs`, `link_routes`, `link_routes6`, `gw_policy`, `gw_policy_put`, `provision`,
`provision_result` (они отвечают там `denied{why: class}`); резолвер зоны
перезапускает юнит наблюдения за файлом списков, а не служба хоста.
"""
from __future__ import annotations

from typing import Annotated, Protocol

from awgbot.core.job.model import JobId, Started
from awgbot.core.route.model import (DEFAULT_DEVS, LAN_ENTRIES, LAN_SLOT_MAX, LISTS, MEMBERS, PING_COUNT_MAX, PROBE_TARGETS,
                                     LINK_ROUTES, PROBE_TIMEOUT_MAX, RULES, SETS, SUBNETS, DefaultRoute, DomainList, Facts, GwPolicy, LanEntry,
                                     LanPrefix, Mark, Members, Net6, PolicyResult, PolicyState, Probe, ProbeTarget, Provisioned, Rule,
                                     SetName, Slot, State, Table)
from awgbot.proto.ops import act, read
from awgbot.proto.types import Addr4, IfName, Max, Min, Net4


class Api(Protocol):
    @act
    def dst_ensure(self, name: SetName) -> bool:
        """Набор адресов назначений есть. Состав не трогается: его наполняет
        резолвер по мере ответов, и запись стёрла бы накопленное."""

    @act
    def src_put(self, name: SetName, addrs: Annotated[tuple[Addr4, ...], Max(MEMBERS)]) -> bool:
        """Набор адресов устройств — состав целиком (пустой — набор есть и пуст)."""

    @act
    def set_del(self, name: SetName) -> bool:
        """Набора больше нет. На него ссылается правило — `invalid`."""

    @act
    def rules_put(self, rules: Annotated[tuple[Rule, ...], Max(RULES)], mark: Mark) -> bool:
        """Правила маркировки — целиком, по порядку; `mark` — бит метки. Правило
        на набор, которого нет или не того вида, — `invalid`."""

    @act
    def hooks_put(self, subnets: Annotated[tuple[Net4, ...], Max(SUBNETS)]) -> bool:
        """Рубильник маркировки: трафик этих подсетей заходит в правила. Пусто —
        маркировка выключена (наборы и правила остаются)."""

    @act
    def clamp_add(self, link: IfName) -> bool:
        """На линке шлюза подрезается MSS соединений, уходящих в него."""

    @act(time="script")
    def domains_put(self, lists: Annotated[tuple[DomainList, ...], Max(LISTS)]) -> bool:
        """Списки доменов резолвера — все разом: какие домены наполняют какие
        наборы назначений. Служба хоста сама собирает конфиг резолвера, проверяет его
        резолвером и перезапускает его (один рестарт на все списки). Не принят
        резолвером или тот не поднялся — прежний конфиг возвращён, `failed`.
        Списки те же — резолвер не трогается (`false`)."""

    @act
    def rule_put(self, table: Table, mark: Mark) -> PolicyResult:
        """Правило «метка `mark` → таблица фичи `table`» ведётся. Это постоянная
        обвязка, не рубильник: само по себе правило трафик не уводит. Образ
        политики (правила и маршруты таблиц; `route.policy`) заводится первой из
        правок, какой бы она ни была; таблица у всех правок одна — другая
        `invalid`. Что из образа не встало — в `missed`; образ принят и так,
        такт ставит недостающее."""

    @act
    def active_put(self, table: Table, link: IfName) -> PolicyResult:
        """Переложить трафик на другой линк: маршрут по умолчанию таблицы фичи
        `table` — в `link`. Одна правка, маркировка не снимается ни на такт."""

    @act
    def slot_put(self, table: Table, slot: Slot, link: IfName, via: Addr4 | None) -> PolicyResult:
        """Слот шлюза: его таблица (`table + slot`) с маршрутом по умолчанию в
        `link` (через `via` для не-p2p линка) и правило «бит слота → его таблица»
        (путь зонда резерва). Линка нет — маршрут в `missed` (`no_link`), такт поставит."""

    @act
    def slot_drop(self, table: Table, slot: Slot) -> PolicyResult:
        """Слот убран: его правило снято, таблица очищена. В образе его не
        было — ядро всё равно проверяется, образ не меняется."""

    @act
    def rfpeer_put(self, table: Table, peer4: Addr4 | None) -> PolicyResult:
        """Правило линка пары: трафик с адреса второй стороны из линка пары — в
        таблицу фичи `table` (РФ-доступ через второй сервер). None — правила
        нет. Образа политики ещё нет — заводится с одним этим правилом."""

    @act
    def lanmap_put(self, entries: Annotated[tuple[LanEntry, ...], Max(LAN_ENTRIES)], space: Net4,
                   prefixes: Annotated[tuple[LanPrefix, ...], Max(LAN_SLOT_MAX)]) -> bool:
        """Таблица адресов в туннеле локальных сетей шлюзов (`inet awg_lan_map`)
        — целиком: записи «слот, линк, настоящая подсеть, двойник», всё
        пространство и префиксы слотов. Служба хоста собирает текст таблицы, проверяет
        его (`nft -c`) и ставит атомарной заменой; тот же образ — хост не
        трогается; записей нет — таблица снимается. Двойник вне префикса слота,
        префикс вне пространства, два линка у слота — `invalid`."""

    @read
    def lanmap_present(self) -> bool:
        """Стоит ли таблица адресов в туннеле в ядре."""

    @read(time="apply")
    def probe(self, targets: Annotated[tuple[ProbeTarget, ...], Max(PROBE_TARGETS)],
              timeout: Annotated[int, Min(1), Max(PROBE_TIMEOUT_MAX)], mark: Mark) -> Probe:
        """Зонд наружу тем путём, которым ходит трафик пользователей: TCP с
        меткой `mark` ко всем целям разом, первый успех — ответ с задержкой.
        Одна попытка; повторы — у вызывающего."""

    @read(time="apply")
    def ping(self, addr: Addr4, count: Annotated[int, Min(1), Max(PING_COUNT_MAX)],
             timeout: Annotated[int, Min(1), Max(PROBE_TIMEOUT_MAX)]) -> int | None:
        """Пинг адреса (шлюз в линке): медиана RTT в миллисекундах; не отвечает — None."""

    @read(time="apply")              # до десятка программ по сроку чтения
    def facts(self, link: IfName | None, subnets: Annotated[tuple[Net4, ...], Max(SUBNETS)]) -> Facts:
        """Обвязка транзита со слов хоста: `ip`, резолвер и его сборка, юнит
        резолвера, интерфейс линка, маршруты подсетей пользователей. Выводы —
        у вызывающего."""

    @read
    def policy_state(self) -> PolicyState:
        """Политика со слов ядра: правило фичи, маршрут её таблицы, слоты, правило
        линка пары. Образа нет — всё пусто."""

    @read
    def default_route(self) -> DefaultRoute:
        """Маршрут по умолчанию основной таблицы: есть ли, интерфейс, шлюз IPv4.
        Ядро не ответило — `failed`."""

    @read
    def default_devs(self) -> Annotated[tuple[IfName, ...], Max(DEFAULT_DEVS)]:
        """Устройства всех маршрутов по умолчанию основной таблицы (и следующих
        узлов составного маршрута), без повторов, в порядке ядра: внешние
        интерфейсы хоста. Маршрутов нет — пусто; ядро не ответило — `failed`
        («не прочиталось» — не «внешних интерфейсов нет»)."""

    @read
    def link_routes(self, dev: IfName) -> Annotated[tuple[Net4, ...], Max(LINK_ROUTES)]:
        """Подсети маршрутов `scope link` интерфейса (его локальные сети со слов
        ядра — то, что генератор обвязки шлюза кладёт в набор `lan4`); без
        повторов, только IPv4 с длиной префикса. Интерфейса нет — пусто."""

    @read
    def link_routes6(self, dev: IfName) -> Annotated[tuple[Net6, ...], Max(LINK_ROUTES)]:
        """Префиксы IPv6 сегмента интерфейса со слов ядра — маршруты без следующего узла
        (`via`), кроме маршрута по умолчанию и мультикаста `ff00::/8`; без повторов, с длиной
        префикса (то, что генератор обвязки шлюза кладёт в набор `lan6` вместе с `fe80::/10` и
        `fc00::/7`). Интерфейса нет или IPv6 на нём нет — пусто; ядро не ответило — `failed`."""

    @read(time="apply")              # две программы по сроку чтения
    def gw_policy(self, table: Table, mark: Mark, uplink: IfName) -> GwPolicy:
        """Политика шлюза «метка → аплинк» со слов ядра: стоит ли правило по
        метке `mark` в таблицу `table` (маска метки любая: правило ставит
        генератор обвязки шлюза без маски) и маршрут по умолчанию таблицы в
        `uplink`. Образа у службы хоста нет — политику шлюза ставит и держит генератор
        обвязки, служба хоста только доставляет недостающее по просьбе."""

    @act
    def gw_policy_put(self, table: Table, mark: Mark, uplink: IfName) -> GwPolicy:
        """Поставить недостающее из политики шлюза: правило по метке без маски
        (как ставит генератор) и маршрут по умолчанию таблицы в `uplink`. Ответ —
        что поставлено этим вызовом; что не встало — строкой в журнал, не отказ:
        следующий тик агента спросит снова."""

    @read
    def state(self) -> State:
        """Что стоит в ядре: наборы и их размер, число правил, рубильник, подрезки. Классы
        `agent`, `cli`."""

    @read
    def members(self, names: Annotated[tuple[SetName, ...], Max(SETS)]) -> tuple[Members, ...]:
        """Состав названных наборов в ядре; набора нет — в ответе его нет."""

    # ── развёртывание обвязки ────────────────────────────────────────────────
    @act
    def provision(self) -> Started:
        """Развернуть обвязку условной маршрутизации на хосте и поднять линк до шлюза —
        заданием `routeprov` (до `PROVISION_S`): юнит резолвера (нет — пакет `dnsmasq`),
        обвязка хоста, её закрепление от перезагрузки, линк. Шаги идут подряд, отказавший
        останавливает остальные. Исход — `provision_result`. Настройки скрипты читают сами:
        параметров у операции нет, окружение вызывающего им не достаётся. Каталога
        скриптов поставки нет — `unavailable{why: scripts}`; развёртывание уже идёт —
        `busy{why: job}`."""

    @read
    def provision_result(self, job: JobId) -> Provisioned:
        """Исход законченного задания развёртывания: шаг, на котором остановилось, и его
        `Ran` (`refused` с причиной скрипта шага, `pkg_install` у пакета резолвера,
        `timeout`). Задания нет, оно чужое или ещё идёт — `invalid{why: unknown, path: job}`."""
