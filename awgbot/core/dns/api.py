"""api.py — договор модуля dns: перехват DNS пользователей, резолвер пользователей и
резолвер администратора на сервере (установка, адреса, записи), вопросы своему резолверу
и обзор mDNS на шлюзе.

Какой адрес слушать и годен ли он — решает агент (`agent/resolver`); состав записей
соседей — `agent/slots/snapshot/smb.py`, `agent/gw/svc`. Записи соседей на шлюзе ставит помощник
локальной сети (`lan.services_put`), не этот модуль.

Классы: все операции — `agent`; `intercept_present` — ещё и `cli` (чтение при остановленном
агенте).
"""
from __future__ import annotations

from typing import Annotated, Final, Protocol

from awgbot.core.dns.model import (ANSWER, MDNS_FOUND, NETS, QNAME, SERVICES, UPSTREAMS, AdminDns, AdminHow, Digest,
                                   DnsBind, MdnsFound, MdnsService, Qclass, Qtype, SmbService, Upstream, UsersDns)
from awgbot.core.job.model import Started
from awgbot.core.model import Ran
from awgbot.proto.ops import act, read
from awgbot.proto.types import Addr4, Max, Net4


class Api(Protocol):
    @read
    def intercept_present(self) -> bool:
        """Стоит ли в ядре таблица перехвата DNS пользователей и отказа DoT. Классы `agent`,
        `cli`."""

    @act(time="script")
    def intercept_apply(self) -> Ran[AdminHow]:
        """Поставить заново таблицу перехвата DNS пользователей и отказа DoT — по принятым
        значениям обвязки хоста (`route.host_put`). Обвязка маршрутизации на хосте не
        закреплена (не разворачивали или откатили) — `unavailable{why: not_deployed}`, таблица
        не ставится; значений обвязки не принимали — `unavailable{why: params}`; генератора
        обвязки на хосте нет — `unavailable{why: scripts}`. Исход скрипта обвязки — `Ran`: отказы исполнителя
        `nft_rejected` (таблица не поставлена), `locked` (замок обвязки занят чужим
        прогоном), `arg_shape` (настройка установки не по форме — ничего не менялось),
        `tool_missing` (на хосте нет nft или iptables — ничего не менялось)."""

    @act(time="script")
    def records_put(self, services: Annotated[tuple[SmbService, ...], Max(SERVICES)],
                    nets: Annotated[tuple[Net4, ...], Max(NETS)], digest: Digest) -> bool:
        """Записи резолвера администратора (сервисы SMB локальных сетей шлюзов для устройств
        администратора в туннеле) — все разом; `nets` — подсети, по обратным зонам которых
        клиент ищет домены обзора; `digest` — отпечаток источника (строка-комментарий файла).
        Служба хоста собирает файл, проверяет конфиг экземпляра резолвером и перезапускает
        его; не принят или не поднялся — прежний файл возвращён, `failed`; перезапуск не уложился
        в срок — прежний файл возвращён и перезапуск повторён, `timeout{why: unit, program:
        systemctl, seconds}` (исход не узнан). Те же записи —
        резолвер не трогается (`false`); записей нет — файл снимается. Запись не по форме
        (`shaped`) или два сервиса на один адрес и порт — `invalid`; экземпляра резолвера
        администратора на хосте нет — `unavailable{why: admin_dns}`.
        `dnsmasq --test` отверг конфиг — `failed{why: test}`; резолвер после перезапуска не активен —
        `failed{why: inactive}`.
        Замок резолвера не дождались — `busy{why: lock}`; два сервиса на один адрес и порт —
        `invalid{why: duplicate}`; резолвер не перезапустился — `failed{why: restart}`."""

    @read
    def query_local(self, name: Annotated[str, Max(QNAME)], qtype: Qtype,
                    qclass: Qclass) -> tuple[Annotated[str, Max(ANSWER)], ...]:
        """Что отдаёт свой резолвер (127.0.0.1) по имени: строки короткого ответа программы,
        как напечатаны; записи нет — пусто. Одна попытка, срок 3 с. Программы нет —
        `unavailable{why: program}`; не ответил — `failed`. Запрос наружу не уходит, если
        резолвер не ходит сам."""

    @read
    def upstreams(self) -> Annotated[tuple[Upstream, ...], Max(UPSTREAMS)]:
        """Апстримы своего резолвера и их счётчики (служебная запись резолвера `servers.bind`
        класса CH; запрос наружу не уходит). Программы нет — `unavailable{why: program}`;
        не ответил или ответ не по форме — `failed`.
        Вывод `dig` не по форме — `failed{why: output}`."""

    @read
    def mdns_ready(self) -> bool:
        """Есть ли на хосте программа обзора mDNS (пакет avahi-utils)."""

    @read(time="apply")
    def mdns_browse(self, service: MdnsService) -> Annotated[tuple[MdnsFound, ...], Max(MDNS_FOUND)]:
        """Что объявляют в локальной сети по mDNS — записями (только IPv4, без повторов).
        Запрос не покидает сегмент сети. Программы нет — `unavailable{why: program}`; обзор
        не удался — `failed`; записей больше предела — первые по порядку программы."""

    # ── резолвер пользователей ───────────────────────────────────────────────
    @read
    def users_state(self) -> UsersDns:
        """Резолвер пользователей: стоит ли его конфиг, какие адреса он слушает, активна ли
        служба. Конфиг есть, а не прочитан — `failed{why: read}`."""

    @read
    def resolver_bind(self) -> DnsBind:
        """Привязка своего экземпляра резолвера по факту: адреса экземпляра по его файлам (резолвер пользователей и
        перехват), состояние и главный процесс юнита (`systemctl show`), слушатели UDP :53 (`ss`) — где порт держит
        свой экземпляр, где чужие (с признаком системной службы dnsmasq по группе процесса); вердикта нет. Файл
        экземпляра есть, а не прочитан — `failed{why: read}`; отказ любой из двух программ — отказ вызова
        (`unavailable{why: program}`, `failed{why: spawn | timeout | exit}` с `program`), а не «никто не слушает»."""

    @act
    def users_install(self, addr: Addr4) -> Started:
        """Поставить резолвер пользователей и слушать `addr` — заданием `usersdns` (до
        `USERS_DNS_S`); исход — `Ran` с `how="installed"`. Отказы исполнителя:
        `pkg_install`, `dnsmasq_test` и `dnsmasq_down` (прежний конфиг возвращён),
        `port_taken` (порт 53 адреса держит чужой процесс), `dnsmasq_host_dns` (держит системная
        служба dnsmasq, и она — DNS самого хоста), `no_addrs`. Предупреждение `dnsmasq_disabled` —
        системную службу dnsmasq, державшую порт, скрипт выключил. Идёт задание того же вида — `busy{why: job}`; отказы входа заданий — по
        правилу `job.model`; каталога скриптов
        поставки нет — `unavailable{why: scripts}`."""

    @act
    def users_listen_add(self, addr: Addr4) -> Started:
        """Резолвер пользователей слушает ещё и `addr` — тем же заданием (`how="added"`);
        отказы — как у `users_install`.
        Идёт такое же задание — `busy{why: job}`."""

    @act
    def users_listen_drop(self, addr: Addr4) -> Started:
        """Резолвер пользователей больше не слушает `addr` — тем же заданием
        (`how="removed"`). Адрес последний — отказ исполнителя `last_addr`: пользователи
        остались бы без DNS."""

    # ── резолвер администратора ──────────────────────────────────────────────
    @read
    def admin_state(self) -> AdminDns:
        """Резолвер администратора: стоит ли экземпляр, его апстрим по конфигу, активна ли
        его служба. Конфиг есть, а не прочитан — `failed{why: read}`."""

    @act(time="script")
    def admin_ensure(self, upstream: Addr4, addr: Addr4) -> Ran[AdminHow]:
        """Поставить резолвер администратора или подтянуть его к текущему; идемпотентно:
        демон трогается только при изменении конфига или юнита. `upstream` — адрес
        резолвера пользователей, которому экземпляр отдаёт всё, кроме своих записей;
        `addr` — адрес самого экземпляра. Отказы исполнителя: `locked` (идёт другой прогон
        скрипта), `no_dnsmasq`, `dnsmasq_test`, `dnsmasq_down`. Идёт другой такой же вызов
        — `busy{why: lock}`; каталога скриптов поставки нет — `unavailable{why: scripts}`."""


# Роли хоста, которым открыта каждая операция: операция есть у роли, чей агент её зовёт, а чтения
# терминала и операции без вызывающего — у роли, чей это ресурс. Служба хоста другой роли операции
# не регистрирует (`unknown_op`): агент шлюза не поставит таблицу файервола сервера и не заведёт
# интерфейс сервера, даже если его код или разводка ошиблись.
SERVED: Final = {"server": frozenset({"admin_ensure", "admin_state", "intercept_apply", "intercept_present",
                                      "records_put", "resolver_bind", "users_install", "users_listen_add",
                                      "users_listen_drop", "users_state"}),
                 "gateway": frozenset({"mdns_browse", "mdns_ready", "query_local", "upstreams"})}
