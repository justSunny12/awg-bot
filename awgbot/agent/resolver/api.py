"""api.py — договор модуля resolver: резолверы пользователей и администратора.

Тревога — по факту, не по одной пробе: первый такт молчания только запоминается, второй подряд — тревога;
восстановление — одно слово. «Одна тревога» — отметка модуля: у резолвера пользователей она ставится выпуском тревоги
(и снимается выпуском восстановления), у резолвера администратора — доставкой (действия «после доставки»); пока
отметка стоит, молчание следующих тактов нового слова не даёт. В режиме `public` резолвер пользователей людям не
нужен: такт его не проверяет. Резолвер администратора проверяется, пока поставлен. Проба — запрос `UDP :53` из
процесса агента (без службы хоста): `PROBE_S` × `PROBE_TRIES`.

Действия над резолверами хоста — заданиями службы хоста (`dns.users_*`, итог — `job.wait`) либо исполнителем
(`dns.admin_ensure`, `dns.intercept_apply` → `Ran`); исполнитель отказал — `failed{why: script, end, ran_why,
detail}`; служба хоста отказала — общей формы `unavailable{via: core, …}`. Гостевой экземпляр резолверами хоста не
управляет: действия — `failed{why: guest}`, чтения — поля `None`.

Модуль объявляет ядру (`resolver/build.py` → `Built`): такт `resolver.watch` (период `monitor`: резолвер
пользователей, затем администратора), шаг старта `resolver.dropin` (дополнение юнита — к версии поставки;
предложение перехода на свой резолвер), замечание `users_silent`, действия «после доставки»
`resolver.admin_alert_armed` / `resolver.admin_alert_disarmed`, проверки настроек `dns_first`, `dns_second`.
"""
from __future__ import annotations

from typing import Final, Protocol

from awgbot.agent.access.model import ADMINS, CHAT, internal, rule
from awgbot.agent.resolver.model import Admin, Decision, Digest, Dns, Records, Users
from awgbot.proto.ops import act, read
from awgbot.proto.types import Addr4, IfName, Net4


class Api(Protocol):
    # ── резолвер пользователей ───────────────────────────────────────────────
    @read
    @rule(ADMINS)
    def users(self) -> Users:
        """Что выдаётся, свой ли это резолвер и что решил администратор. Ходит к службе хоста (`dns.users_state`);
        её отказ — поля `None`."""

    @read
    @internal
    def dns_for(self, iface: IfName) -> Dns:
        """Адреса DNS для конфига устройства на этом интерфейсе: у интерфейса окна переезда, когда двойникам
        назначен свой резолвер, — он в оба поля; иначе — выдаваемые адреса (пустой второй — `dns2 = None`).
        Мгновенная."""

    @read
    @rule(ADMINS)
    def offer_due(self) -> bool:
        """Предлагать ли переход на свой резолвер: адрес публичный, решения ещё нет. Мгновенная."""

    @act
    @rule(ADMINS, via=CHAT)
    def decision_put(self, value: Decision) -> None:
        """Записать решение администратора."""

    @read
    @internal
    def for_moving(self) -> bool:
        """Получат ли двойники переезда свой резолвер: выдаваемый адрес уже свой (он умрёт со старым интерфейсом)
        или администратор решил перейти."""

    @act(time="script")
    @internal
    def moving_start(self, iface: IfName) -> Addr4 | None:
        """Перед рождением двойников: резолвер слушает адрес подсети интерфейса окна (`dns.users_install` либо
        `users_listen_add`), адрес — в свою настройку `app.awg.migration_dns`; ответ — этот адрес, `None` —
        двойникам резолвер не нужен. Не вышло — отказ: рождать двойников с мёртвым DNS нельзя. До `MOVING_S`."""

    @read
    @internal
    def moving_addr(self) -> Addr4 | None:
        """Адрес резолвера двойников окна переезда — своя настройка `app.awg.migration_dns` (её пишет `moving_start`,
        снимают `moving_promote` и `moving_cancel`); `None` — двойникам свой резолвер не назначен. Резерву: DNS гостевой
        зоны второго сервера. Мгновенная."""

    @act(time="script")
    @internal
    def moving_promote(self, old: IfName) -> Addr4 | None:
        """Конец переезда: выдаваемые адреса — адрес двойников, адрес подсети `old` с резолвера снят, решение
        стёрто; резолвер администратора подтянут к новому адресу. `None` — переезд шёл без своего DNS."""

    @act(time="script")
    @internal
    def moving_cancel(self) -> None:
        """Отмена переезда: адрес двойников с резолвера снимается, настройка очищается; решение остаётся."""

    # ── резолвер администратора ──────────────────────────────────────────────
    @read
    @internal
    def admin(self) -> Admin:
        """Адрес, поставлен ли, отвечает ли. Адрес из настройки годится только частный вне подсетей пользователей
        (`peers.ifaces`), иначе — умолчание. Ходит к службе хоста (`dns.admin_state`) и пробой; отказ — поля
        `None`."""

    @read
    @internal
    def admin_addr(self) -> Addr4:
        """Адрес резолвера администратора в туннеле — тот же, что в `admin()`, без похода к службе хоста и без
        пробы: тем, кому нужен только адрес (он занят в пространстве адресов туннеля). Мгновенная."""

    @act(time="script")
    @internal
    def admin_ensure(self) -> bool:
        """Поставить резолвер администратора или подтянуть его к нынешнему адресу резолвера пользователей и к юниту
        из поставки (`dns.admin_ensure`). `True` — стоит; своего резолвера пользователей нет — `False` (ставить не
        к чему)."""

    @act(time="script")
    @internal
    def admin_records_put(self, records: Records, nets: list[Net4], digest: Digest) -> bool:
        """Записи резолвера администратора — все разом (`dns.records_put`); `nets` — подсети, по обратным зонам
        которых ищут домены обзора. `False` — те же записи. Резолвера нет — `failed{why: not_installed}`; запись
        не по форме — `failed{why: record}`."""

    @act(time="script")
    @internal
    def intercept_refresh(self) -> bool:
        """Таблицу перехвата DNS пользователей — заново, по нынешним адресам (`dns.intercept_apply`). `False` —
        обвязка маршрутизации не развёрнута: служба хоста отвечает `unavailable{why: not_deployed}` и таблицу не
        ставит (перехвата там нет). Наличие таблицы в ядре (`dns.intercept_present`) повода не отменяет: таблицы
        может не быть как раз потому, что её пора поставить заново."""


_ALL: Final = frozenset({"users", "dns_for", "offer_due", "decision_put", "for_moving", "moving_start",
                         "moving_addr", "moving_promote", "moving_cancel", "admin", "admin_addr", "admin_ensure",
                         "admin_records_put", "intercept_refresh"})
# у гостевого экземпляра модуль собирается: его чтения зовут экраны и конфиги; действия отвечают `failed{why: guest}`
SERVED: Final = {"server": _ALL, "gateway": frozenset(), "guest": _ALL}
