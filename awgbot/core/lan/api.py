"""api.py — договор модуля lan: помощники локальной сети шлюза под службой хоста.

Правки идут дольше класса «скрипт» (ожидание общего замка списков, перезапуск
резолвера, вопрос резолверу по каждому домену) — это задания (`Started`); исход —
`job.wait` (`Ran`), данные исхода — чтениями этого модуля. Помощника нет на диске —
`unavailable{why: script}` до задания; идёт задание того же вида — `busy{why: job}`;
отказы входа заданий — по правилу `job.model`.
Файлы, которые помощник читает (полный список, домены для набора, записи сервисов),
служба хоста пишет сама из данных вызова — агент путей не называет. Канон своих
списков и что считать доменом — у агента (`agent/gw/own`); состав записей соседей —
`agent/gw/svc`.

Классы: все операции — `agent`.
"""
from __future__ import annotations

from typing import Annotated, Final, Protocol

from awgbot.core.job.model import JobId, Started
from awgbot.core.lan.model import (DOMAINS, Domain, DomainCmd, DomainEdit, FeedName, ListsState, OwnFiles, OwnLists,
                                   ResolverBind, ServiceNets, Services)
from awgbot.proto.ops import act, read
from awgbot.proto.types import Fd, Max, Min


class Api(Protocol):
    @read
    def lists_state(self) -> ListsState:
        """Списки со слов хоста: итог последнего прогона помощника списков, размер своих
        списков и есть ли помощник списков на диске (`lists_helper`). Итога ещё не было —
        `updated_at=None`, счётчики 0; файл итога есть, а не прочитан — `failed{why: read}`."""

    @read
    def resolver_bind(self) -> ResolverBind:
        """Привязка своего резолвера шлюза по факту: состояние и главный процесс юнита (`systemctl show`) и
        слушатели UDP :53 (`ss`, только при запущенном юните) — где порт держит свой экземпляр, где чужие; вердикта нет. Отказ любой из двух
        программ — отказ вызова (`unavailable{why: program}`, `failed{why: spawn | timeout | exit}` с `program`),
        а не «никто не слушает»."""

    @act
    def lists_refresh(self, from_feed: bool) -> Started:
        """Обновить списки VPN-транзита — заданием `lanlists` (до `LISTS_S`). `from_feed` —
        фиды не качать, а взять готовыми из каталога фидов шлюза (их привёз канал линка:
        `feed_put`). Исход — `Ran[ListsHow]`; отказ исполнителя — код первой отказавшей
        части по порядку вывода (`lists_busy`, `untouched`, `feed_*`, `nets_*`,
        `write_reverted`, `dnsmasq_test`, `dnsmasq_down`, `nft_rejected`, `state_write`);
        что встало, а что нет, — `lists_state`."""

    @act
    def feed_put(self, name: FeedName, data: Fd) -> None:
        """Положить фид `name` в каталог фидов шлюза — содержимое дескриптором (обычный
        файл, с начала); ложится закладкой. Больше `FEED_MAX` — `limit{why: file}`; не
        записан — `failed{why: write}`.
        Имя вне перечня — `invalid{why: enum}`.
        Дескриптор не обычного файла — `invalid{why: fd_kind}`."""

    @act
    def domain_edit(self, cmd: DomainCmd, domains: Annotated[tuple[Domain, ...], Min(1), Max(DOMAINS)]) -> Started:
        """Правка своих списков — заданием `landomain` (до `DOMAIN_S`); исход —
        `Ran[DomainHow]` (`same` — списки не изменились), построчный итог —
        `domain_result`. Отказы исполнителя: `lists_busy` (обновление списков ещё идёт),
        `untouched` (рабочий шаг не прошёл — списки не тронуты), `write_reverted`,
        `dnsmasq_test`, `dnsmasq_down` (списки возвращены). Предупреждение `fill_skipped` —
        списки применены, набор сразу не наполнен. Домен не по форме — `invalid`.
        Команда вне перечня — `invalid{why: enum}`; без доменов — `invalid{why: empty}`; помощника нет на диске
        — `unavailable{why: script}`."""

    @read(time="apply")
    def domain_result(self, job: JobId) -> DomainEdit:
        """Итог законченного задания правки или полного списка. Задания нет, оно чужое или
        ещё идёт — `invalid{why: unknown, path: job}`."""

    @read
    def domain_print(self) -> OwnFiles:
        """Отпечаток обоих файлов своих списков — сверка «на хосте то же, что в каноне» без
        чтения списков целиком — и есть ли каждый файл. Файла нет или он не прочитан — «-» на
        его месте в отпечатке (не отпечаток пустого списка); нет файла — его признак `False`:
        по отпечатку «нет файла» неотличимо от правки, по признаку — отличимо."""

    @read(time="apply")
    def domain_list(self) -> OwnLists:
        """Свои списки целиком; длиннее предела — `limit{why: domains}` (обрезанный список
        читался бы как удаление)."""

    @act
    def domain_sync(self, vpn: Annotated[tuple[Domain, ...], Max(DOMAINS)],
                    ru: Annotated[tuple[Domain, ...], Max(DOMAINS)]) -> Started:
        """Полный список своих доменов — заданием `landomain` (до `DOMAIN_S`); исход и
        отказы — как у `domain_edit`, плюс `sync_shape`. В сумме больше `DOMAINS` —
        `limit{why: domains}`; домен в обоих списках — `invalid{why: duplicate}`."""

    @act
    def domain_fill(self, domains: Annotated[tuple[Domain, ...], Min(1), Max(DOMAINS)]) -> Started:
        """Адреса доменов «в туннель» — в набор — заданием `lanfill` (вопрос резолверу по
        каждому, до `FILL_S`); исход — `Ran[ListsHow]`, отказ исполнителя `untouched`.
        Без доменов — `invalid{why: empty}`."""

    @act
    def services_put(self, services: Services, nets: ServiceNets) -> Started:
        """Записи сервисов соседних сетей — заданием `lansvc` (до `DOMAIN_S`): файл записей
        собирает служба хоста (тот же рендер, что у резолвера администратора); пусто —
        записи снимаются. Запись не по форме (`dns.model.shaped`) или две на один адрес и
        порт — `invalid`. Исход — `Ran[DomainHow]`; отказы исполнителя: `lists_busy`,
        `untouched`, `svc_empty`, `svc_whitelist`, `write_reverted`, `dnsmasq_test`,
        `dnsmasq_down`.
        Две записи на один адрес и порт — `invalid{why: duplicate}`."""


# Роли хоста, которым открыта каждая операция: операция есть у роли, чей агент её зовёт, а чтения
# терминала и операции без вызывающего — у роли, чей это ресурс. Служба хоста другой роли операции
# не регистрирует (`unknown_op`): агент шлюза не поставит таблицу файервола сервера и не заведёт
# интерфейс сервера, даже если его код или разводка ошиблись.
SERVED: Final = {"server": frozenset(),
                 "gateway": frozenset({"domain_edit", "domain_fill", "domain_list", "domain_print",
                                        "domain_result", "domain_sync", "feed_put", "lists_refresh", "lists_state",
                                        "resolver_bind", "services_put"})}
