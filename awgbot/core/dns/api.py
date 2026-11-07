"""api.py — договор модуля dns: перехват DNS пользователей, записи резолвера администратора."""
from __future__ import annotations

from typing import Annotated, Protocol

from awgbot.core.dns.model import ANSWER, DIGEST, MDNS_OUT, NETS, QNAME, SERVICES, MdnsService, Qclass, Qtype, SmbService
from awgbot.proto.ops import act, read
from awgbot.proto.types import Max, Net4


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
