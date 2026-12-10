"""api.py — договор модуля route: VPN-транзит — маркировка, политика маршрутизации,
списки доменов резолвера, адреса локальных сетей в туннеле, зонды наружу, факты обвязки,
развёртывание обвязки заданием.

Команды — правки образа таблицы транзита: служба хоста держит образ целиком и после
каждой правки приводит к нему ядро одной операцией. Ответ действия — изменился ли
образ; образ тот же — хост не трогается. Выбор активного шлюза, живость и состав
наборов — у агента (`agent/routing`); раскладка адресов в туннеле — `agent/slots`.

Классы: все операции — `agent`; `state` — ещё и `cli` (чтение при остановленном агенте).
"""
from __future__ import annotations

from typing import Annotated, Final, Protocol

from awgbot.core.job.model import JobId, Started
from awgbot.core.route.model import (DEFAULT_DEVS, LAN_ENTRIES, LAN_SLOT_MAX, LISTS, MEMBERS, PING_COUNT_MAX, PROBE_TARGETS,
                                     LINK_ROUTES, PROBE_TIMEOUT_MAX, RULES, SETS, SUBNETS, DefaultRoute, DomainList, Facts, GwPolicy, HostParams,
                                     LanEntry, LanPrefix, LinkKeepalive, Mark, Members, Net6, PolicyResult, PolicyState, Probe, ProbeTarget, Provisioned, Rule,
                                     SetName, SetSize, Slot, State, Table)
from awgbot.proto.ops import act, read
from awgbot.proto.types import Addr4, IfName, Max, Min, Net4


class Api(Protocol):
    @act
    def dst_ensure(self, name: SetName) -> bool:
        """Набор адресов назначений есть. Состав не трогается: его наполняет
        резолвер по мере ответов, и запись стёрла бы накопленное.
        Наборов больше предела — `limit{why: sets}`; имя набора устройств, на который как на набор
        устройств ссылается правило, — `invalid{why: set}`, ничего не меняется."""

    @act
    def src_put(self, name: SetName, addrs: Annotated[tuple[Addr4, ...], Max(MEMBERS)]) -> bool:
        """Набор адресов устройств — состав целиком (пустой — набор есть и пуст). Нового набора
        сверх предела — `limit{why: sets}`; имя набора назначений, на который как на набор назначений
        ссылается правило, — `invalid{why: set}`, ничего не меняется."""

    @act
    def set_del(self, name: SetName) -> bool:
        """Набора больше нет. На него ссылается правило — `invalid{why: in_use}`."""

    @act
    def rules_put(self, rules: Annotated[tuple[Rule, ...], Max(RULES)], mark: Mark) -> bool:
        """Правила маркировки — целиком, по порядку; `mark` — бит метки. Правило
        на набор, которого нет или не того вида, — `invalid{why: set}`."""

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
        резолвером или тот не поднялся — прежний конфиг возвращён, `failed`; перезапуск не
        уложился в срок — прежний конфиг возвращён и перезапуск повторён, `timeout{why: unit,
        program: systemctl, seconds}` (исход не узнан). Списки те же — резолвер не трогается
        (`false`).
        Имя списка не по форме или повтор — `invalid{why: name}`; домен не по форме — `invalid{why: domain}`;
        `dnsmasq --test` отверг конфиг — `failed{why: test}`.
        Резолвер не перезапустился — `failed{why: restart}`."""

    @act
    def rule_put(self, table: Table, mark: Mark) -> PolicyResult:
        """Правило «метка `mark` → таблица фичи `table`» ведётся. Это постоянная
        обвязка, не рубильник: само по себе правило трафик не уводит. Образ
        политики (правила и маршруты таблиц; `route.policy`) заводится первой из
        правок, какой бы она ни была; таблица у всех правок одна — другая
        `invalid`. Что из образа не встало — в `missed`; образ принят и так,
        такт ставит недостающее. Таблица, чей отрезок с таблицами слотов
        `[table, table + 30]` задевает служебные таблицы ядра (253–255), —
        `invalid{path: table, why: range}` у этой правки и у `active_put`,
        `slot_put`, `slot_drop`: до замка, образа и команд ядра."""

    @act
    def active_put(self, table: Table, link: IfName | None) -> PolicyResult:
        """Переложить трафик на другой линк: маршрут по умолчанию таблицы фичи
        `table` — в `link`. Одна правка, маркировка не снимается ни на такт.
        `link` — None: маршрута нет (шлюзов не осталось) — образ без маршрута,
        стоявший в ядре маршрут по умолчанию таблицы снят, такт о таблице фичи
        ядро больше не спрашивает. Образа нет или маршрута в нём нет — образ не
        меняется и не заводится (`changed` — false), ядро всё равно проверяется:
        повтор доводит снятие, не дошедшее до ядра.
        Таблица фичи не та — `invalid{why: mismatch}`; номер таблицы вне допустимых —
        `invalid{why: range}`."""

    @act
    def slot_put(self, table: Table, slot: Slot, link: IfName, via: Addr4 | None) -> PolicyResult:
        """Слот шлюза: его таблица (`table + slot`) с маршрутом по умолчанию в
        `link` (через `via` для не-p2p линка) и правило «бит слота → его таблица»
        (путь зонда резервного слота). Линка нет — маршрут в `missed` (`no_link`), такт поставит.
        Номер таблицы вне допустимых — `invalid{why: range}`."""

    @act
    def slot_drop(self, table: Table, slot: Slot) -> PolicyResult:
        """Слот убран: его правило снято, таблица очищена. В образе его не
        было — ядро всё равно проверяется, образ не меняется.
        Таблица слота не та — `invalid{why: mismatch}`.
        Номер таблицы вне допустимых — `invalid{why: range}`."""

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
        """Политика со слов ядра: правило фичи, маршрут её таблицы, слоты. Образа нет — всё пусто. Ядро не
        ответило или срок чтения вышел между командами — `failed{why: timeout, program: ip}`."""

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
        обвязки, служба хоста только доставляет недостающее по просьбе. Таблица —
        служебная таблица ядра (253–255) — `invalid{path: table, why: range}`."""

    @act
    def gw_policy_put(self, table: Table, mark: Mark, uplink: IfName) -> GwPolicy:
        """Поставить недостающее из политики шлюза: правило по метке без маски
        (как ставит генератор) и маршрут по умолчанию таблицы в `uplink`. Ответ —
        что поставлено этим вызовом; что не встало — строкой в журнал, не отказ:
        следующий тик агента спросит снова. Таблица — служебная таблица ядра —
        `invalid{path: table, why: range}`, ядро не тронуто."""

    @read
    def state(self) -> State:
        """Что стоит в ядре: наборы (имя и вид), число правил, рубильник, подрезки; состав и
        размеры наборов не читаются. Классы `agent`, `cli`."""

    @read
    def members(self, names: Annotated[tuple[SetName, ...], Max(SETS)]) -> tuple[Members, ...]:
        """Состав названных наборов в ядре; набора нет — в ответе его нет."""

    @read(time="apply")
    def sizes(self, names: Annotated[tuple[SetName, ...], Max(SETS)]) -> tuple[SetSize, ...]:
        """Сколько адресов в названных наборах; набора нет — в ответе его нет. Читает элементы
        наборов: зовётся по случаю (диагностика), не тактом."""

    # ── развёртывание обвязки ────────────────────────────────────────────────
    @act(time="script")
    def host_put(self, params: HostParams) -> bool:
        """Значения обвязки хоста — целиком (образ `route.host`): по ним идут развёртывание, юнит
        закрепления и таблица перехвата DNS. Служба хоста пишет из образа файл окружения юнита
        закрепления и тактом возвращает его, если файл правили или подменили. Тот же образ — `false`,
        хост не трогается. Новый — файл переписан, таблица перехвата поставлена заново там, где обвязка
        закреплена; правила обвязки (`--apply`) не трогаются до перезагрузки или нового развёртывания.
        Значение не по форме — `invalid`."""

    @act
    def provision(self, keepalive: LinkKeepalive) -> Started:
        """Развернуть обвязку условной маршрутизации на хосте и поднять линк до шлюза —
        заданием `routeprov` (до `PROVISION_S`): программа резолвера (пакет `dnsmasq-base` не
        стоит или не доустановлен — он ставится; системной службы dnsmasq этот шаг не ставит),
        обвязка хоста, её закрепление от перезагрузки, линк. Шаги идут подряд, отказавший
        останавливает остальные. Исход — `provision_result`. Значения скриптам — из принятого
        `host_put`; `keepalive` — период поддержания связи линка (как у пиров устройств). Окружение
        вызывающего скриптам не достаётся. Каталога скриптов поставки нет — `unavailable{why:
        scripts}`; значений обвязки не принимали — `unavailable{why: params}`; `keepalive` не по
        форме — `invalid`; развёртывание уже идёт — `busy{why: job}`; отказы входа заданий — по правилу `job.model`.
        Идёт установка, фиксация, откат или восстановление выпуска — `busy{why: update}`."""

    @read
    def provision_result(self, job: JobId) -> Provisioned:
        """Исход законченного задания развёртывания: шаг, на котором остановилось, и его
        `Ran` (`refused` с причиной скрипта шага, `pkg_install` у пакета резолвера, `read`
        у шага `unit` — ответ dpkg о пакете не прочитан, `timeout`). Задания нет, оно чужое или ещё идёт — `invalid{why: unknown, path: job}`."""


# Роли хоста, которым открыта каждая операция: операция есть у роли, чей агент её зовёт, а чтения
# терминала и операции без вызывающего — у роли, чей это ресурс. Служба хоста другой роли операции
# не регистрирует (`unknown_op`): агент шлюза не поставит таблицу файервола сервера и не заведёт
# интерфейс сервера, даже если его код или разводка ошиблись.
SERVED: Final = {"server": frozenset({"active_put", "clamp_add", "default_devs", "domains_put", "dst_ensure",
                                      "facts", "hooks_put", "host_put", "lanmap_present", "lanmap_put", "members",
                                      "ping", "policy_state", "probe", "provision", "provision_result", "rule_put",
                                      "rules_put", "set_del", "sizes", "slot_drop", "slot_put", "src_put", "state"}),
                 "gateway": frozenset({"default_route", "gw_policy", "gw_policy_put", "link_routes", "link_routes6"})}
