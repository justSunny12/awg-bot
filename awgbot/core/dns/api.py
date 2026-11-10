"""api.py — договор модуля dns: перехват DNS пользователей, записи резолвера администратора,
резолверы хоста скриптами поставки."""
from __future__ import annotations

from typing import Annotated, Protocol

from awgbot.core.dns.model import (ANSWER, DIGEST, MDNS_OUT, NETS, QNAME, SERVICES, MdnsService, Qclass, Qtype, ResolverMode,
                                   SmbService)
from awgbot.core.job.model import Started
from awgbot.core.link.model import Script
from awgbot.proto.ops import act, read
from awgbot.proto.types import Addr4, Max, Net4


class Api(Protocol):
    @read
    def intercept_present(self) -> bool:
        """Стоит ли в ядре таблица перехвата DNS пользователей и отказа DoT."""

    @act(time="script")
    def intercept_apply(self) -> None:
        """Поставить заново таблицу перехвата DNS пользователей и отказа DoT —
        по текущим настройкам установки (после смены адреса резолвера). Прежние
        правила iptables того же назначения снимаются после того, как таблица
        встала. Обвязка маршрутизации на хосте не закреплена (не разворачивали
        или откатили) — `unavailable{why: not_deployed}`, таблица не ставится;
        генератора обвязки на хосте нет — `unavailable`."""

    @act(time="script")
    def records_put(self, services: Annotated[tuple[SmbService, ...], Max(SERVICES)],
                    nets: Annotated[tuple[Net4, ...], Max(NETS)], digest: Annotated[str, Max(DIGEST)]) -> bool:
        """Записи резолвера администратора (сервисы SMB локальных сетей шлюзов
        для устройств администратора в туннеле) — все разом; `nets` — подсети,
        по обратным зонам которых клиент ищет домены обзора; `digest` —
        отпечаток источника (строка-комментарий файла). Core собирает файл,
        проверяет конфиг экземпляра резолвером и перезапускает его; не принят
        или не поднялся — прежний файл возвращён, `failed`. Те же записи —
        резолвер не трогается (`false`); записей нет — файл снимается. Запись не
        по форме или два сервиса на один адрес и порт — `invalid`; экземпляра
        резолвера администратора на хосте нет — `unavailable{why: admin_dns}`."""

    @read
    def query_local(self, name: Annotated[str, Max(QNAME)], qtype: Qtype, qclass: Qclass) -> tuple[Annotated[str, Max(ANSWER)], ...]:
        """Что отдаёт свой резолвер (127.0.0.1) по имени: строки короткого
        ответа программы, как напечатаны; записи нет — пусто. Одна попытка, срок
        3 с. Программы нет — `unavailable`; не ответил — `failed`. Запрос наружу
        не уходит, если резолвер не ходит сам: `servers.bind` класса CH — его
        собственная статистика апстримов."""

    @read
    def mdns_ready(self) -> bool:
        """Есть ли на хосте программа обзора mDNS (пакет avahi-utils)."""

    @read(time="apply")
    def mdns_browse(self, service: MdnsService) -> Annotated[str, Max(MDNS_OUT)]:
        """Что объявляют в локальной сети по mDNS (`avahi-browse -rtpk`): вывод
        программы построчно, разбор — у вызывающего. Запрос не покидает сегмент
        сети. Программы нет — `unavailable`; обзор не удался — `failed`; вывод
        длиннее предела — обрезан по строке."""

    # ── резолверы хоста скриптами поставки ───────────────────────────────────
    @act(time="script")
    def admin_ensure(self, upstream: Addr4, addr: Addr4) -> Script:
        """Поставить резолвер администратора или подтянуть его к текущему
        (`awg-admin-dns-setup.sh install`): `upstream` — адрес резолвера
        пользователей, которому экземпляр отдаёт всё, кроме своих записей;
        `addr` — адрес самого экземпляра. Каталог экземпляра — константа core.
        Скрипт идемпотентен: демон трогается только при изменении конфига или
        юнита. Итог — как у скрипта: код не 0 — `ok=false`, `how` «rc N» и его
        вывод; не уложился в срок (110 с) — `how` «timeout». Идёт другой такой
        же вызов — `busy{why: lock}`; каталога скриптов поставки нет —
        `unavailable{why: scripts}`."""

    @act
    def users_resolver(self, mode: ResolverMode, addr: Addr4 | None) -> Started:
        """Резолвер пользователей (`awg-resolver-setup.sh <режим> [адрес]`) —
        заданием `usersdns` (до 240 с): `dropin` — override юнита к версии из
        поставки, демон не трогается; `install` — поставить и слушать `addr`;
        `add` — слушать ещё и `addr`; `remove` — снять `addr`. Режимам с адресом
        он обязателен, у `dropin` его нет — иначе `invalid`. Конфиг резолвера —
        константа core. Итог задания: код не 0 — `how` «rc N» и вывод скрипта;
        срок — «timeout». Идёт задание того же вида — `busy{why: job}`; каталога
        скриптов поставки нет — `unavailable{why: scripts}`."""
