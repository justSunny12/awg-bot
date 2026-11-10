"""api.py — договор модуля lan: помощники локальной сети шлюза под core.

Помощников три, их кладёт скрипт обвязки шлюза: `awg-lan-lists.sh` (фиды
списков VPN-транзита), `awg-lan-domain.sh` (свои списки доменов),
`awg-lan-services.sh` (записи сервисов соседних сетей для резолвера). Пути —
константы core; файлы, которые помощник читает (полный список, домены для
набора, записи), core пишет сам из текста вызова — агент путей не называет.
Каталог фидов кладёт агент: фиды в строку провода не помещаются.

Правки идут дольше класса «скрипт» (ожидание общего замка списков, рестарт
резолвера, dig по каждому домену) — это задания (`Started`, итог —
`job.wait`): правка и полный список — одного вида, разом не идут. Помощника
нет на диске — `unavailable{why: script}` до задания; идёт задание того же
вида — `busy{why: job}`.
"""
from __future__ import annotations

from typing import Annotated, Protocol

from awgbot.core.job.model import JobId, Started
from awgbot.core.lan.model import DOMAINS, SVC_TEXT, SYNC_TEXT, Domain, DomainCmd, Output
from awgbot.proto.ops import act, read
from awgbot.proto.types import Max, Min


class Api(Protocol):
    @act
    def lists_refresh(self, from_feed: bool) -> Started:
        """Обновить списки VPN-транзита (`awg-lan-lists.sh`) — заданием `lanlists`
        (до 600 с). `from_feed` — фиды не качать, а взять готовыми из каталога
        фидов шлюза (их привёз канал линка и положил агент)."""

    @act
    def domain_edit(self, cmd: DomainCmd, domains: Annotated[tuple[Domain, ...], Min(1), Max(DOMAINS)],
                    html: bool) -> Started:
        """Правка своих списков (`awg-lan-domain.sh add|ru|del <домен…>`) — заданием
        `landomain` (до 150 с). `html` — домены в строках итога моноширинным
        (`AWG_HTML=1`: вывод уходит в чат). Домен не по форме — `invalid`."""

    @read(time="apply")
    def domain_list(self) -> Output:
        """Свои списки строками «vpn <домен>» / «ru <домен>» (`list`), целиком;
        длиннее предела — `limit` (обрезанный список читался бы как удаление)."""

    @act
    def domain_sync(self, text: Annotated[str, Max(SYNC_TEXT)]) -> Started:
        """Полный список своих доменов (`sync`) — заданием `landomain` (до 150 с):
        `text` — строки «vpn <домен>» / «ru <домен>», core кладёт их файлом и
        зовёт помощник с его путём. Строка не по форме — `invalid`."""

    @act
    def domain_fill(self, domains: Annotated[tuple[Domain, ...], Min(1), Max(DOMAINS)]) -> Started:
        """Адреса доменов «в туннель» — в набор (`fill`) — заданием `lanfill`
        (dig по каждому, до 1800 с): домены core кладёт файлом сам."""

    @act
    def services_put(self, text: Annotated[str, Max(SVC_TEXT)]) -> Started:
        """Записи сервисов соседних сетей (`awg-lan-services.sh`) — заданием
        `lansvc` (до 150 с): `text` — файл записей (каждая строка — по белому
        списку шаблонов, иначе `invalid`), core кладёт его и зовёт помощник с
        путём; пусто — помощник без аргумента (файл записей снимается)."""

    @read(time="apply")
    def output(self, id: JobId) -> Output:
        """Вывод законченного задания модуля целиком (итог `job.wait` несёт только
        хвост). Задания нет, оно чужое или ещё идёт — `invalid{id: unknown}`."""
