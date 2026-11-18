"""api.py — договор модуля firewall: таблица файервола хоста и фильтр входа.

Договор — два протокола одного файла: `Inbound` — вход на хост (фильтр, список, порт входа;
его исполняет и шлюз — сторона `gw.sshaccess`, различия: проб нет, схлопывание
пересекающихся записей, включение перевыставлением обвязки; постоянное правило входа из туннеля и фильтр снаружи
для IPv4 и IPv6 — те же по смыслу) и `Table` — таблица хоста и пробы входа (только сервер). `Api` сервера — оба.

Вход по SSH из туннеля — постоянное правило таблицы, при включённом и при выключенном фильтре (форма «только NAT»
тоже несёт его): из подсетей пользователей (`peers.ifaces()`) к порту sshd пускаются только адреса устройств
администратора (`devices.admin_addresses()`: множество меняется с устройствами и профилем администратора — сверку
будят коммиты `devices`, `users`) и записи списка входа, лежащие внутри подсетей пользователей; остальное из туннеля к
этим портам отбрасывается до рукопожатия TCP; идущие сеансы правило не рвёт. Включённый фильтр входа и его список
это множество только расширяют: туннельный адрес списка пускается из туннеля и при выключенном фильтре, внешний —
снаружи при включённом. Порты правила — порт таблицы (`app.network.ssh_port`) и все порты, которые слушает sshd
(порт `Sshd`); sshd не узнать — порт таблицы и порты правила, принятые прежде (`fw.host_accepted`): правило по
незнанию не сужается и не переставляется на догадку.

Постановка таблицы — одна на все случаи: правка списка, включение, сверка, смена фактов соседей. Таблица, собранная
без факта, который не узнать, не ставится: принятая остаётся. Пока идёт проба, настройки не меняются; любая
постановка, заставшая в ядре конец пробы, закрывает её запись — итогом «подтверждена», если шло подтверждение, иначе
«оборвана» или «срок вышел». Подтвердить можно, только пока проба идёт; подтверждает и отменяет администратор любым
каналом, номером пробы (чужая кнопка идущую пробу не трогает). Из чата адрес убирается и фильтр включается сразу: чат
от входа по SSH не зависит. С терминала сужение идёт пробой. О начале и об итоге каждой пробы модуль
выпускает событие тем же шагом, что открывает и закрывает её запись (ключ обновляемого сообщения — `trial:{trial}`);
итог есть и в ответе операции, которая его получила.

Отказ службы хоста — общей формы `unavailable{via: core, op, code, why, detail}`. Гостевой экземпляр модуль не
собирает.

Линки слотов модуль берёт у `slots` целиком (`fw_links`): линк слота, чей шлюз другой линии выпуска, остаётся в
таблице, как любой (порт, NAT, карантин сопряжения) — сервер держит его линк и выход наружу.

Модуль объявляет ядру (`firewall/build.py` → `Built`): такты `firewall.sync` (период `monitor`), `firewall.trial`
(по сроку пробы), замечания (`RemarkCode`), логическое имя `firewall.open_told`. Исполняет порты `routing.Nat` и
`slots.Filter` (`refresh`, `enabled`). Порты у себя: `Sections` (резерв), `Sshd` (`sshaccess`).
"""
from __future__ import annotations

from typing import Final, Protocol

from awgbot.agent.access.model import ADMINS, ON_HOST, TERMINAL, internal, rule
from awgbot.agent.firewall.model import (Added, Entries, Extra, Filter, Off, OsUser, Plan, Relay, Removed, Resolved,
                                         HostTable, Rivals, Synced, Trial, TrialEnd, TrialId, TrialSeconds)
from awgbot.proto.ops import act, read
from awgbot.proto.types import Port

# каналы действий — `access.model`: `ON_HOST` — чат и терминал хоста (на шлюзе — бот шлюза и его терминал) — у правки
# списка, включения и итога пробы; `TERMINAL` — только терминал


class FactsUnknown(Exception):
    """Порт `Sections` не узнал раздел (служба хоста молчит о зоне): таблица не собирается, принятая остаётся."""


class Sections(Protocol):
    """Порт у firewall; привязка — `reserve` (`reserve/serves.py`, одним ответом: пара, РФ-доступ через второй
    сервер, ответчик кворума, зона, выход зоны в Telegram, порты линков зоны). Таблица собирается в одном вызове —
    событием не снять. Роль без пары — «разделов нет» (`firewall/serves.py::NoSections`)."""

    def extra(self) -> Extra:
        """Нынешние разделы. Не узнать — `FactsUnknown`."""


class Sshd(Protocol):
    """Порт у firewall; привязка — `sshaccess` (`sshaccess/serves.py`, над `host.sshd_listening`). Порты sshd нужны в
    том же вызове, что собирает таблицу, — событием не снять. Роль без `sshaccess` своей таблицы не собирает."""

    def listening(self) -> list[Port] | None:
        """Порты, которые слушает sshd: пусто — sshd не запущен; `None` — узнать не удалось."""


class Inbound(Protocol):
    """Вход на хост: фильтр, список входа, порт входа. Исполняют: сервер и шлюз (`gw.sshaccess`)."""

    @read
    @rule(ADMINS)
    def filter(self) -> Filter:
        """Настройки фильтра. Мгновенная."""

    @read
    @internal
    def enabled(self) -> bool:
        """Включён ли фильтр. Мгновенная."""

    @read
    @rule(ADMINS)
    def resolved(self) -> Resolved:
        """Что из списка входа встаёт адресами — с разрешением имён из процесса агента (≤ 3 с на имя, память ответа
        15 мин; DNS молчит — прежний ответ) и адресами, удержанными из принятой таблицы (`fw.host_accepted`)."""

    @read
    @rule(ADMINS)
    def rivals(self) -> Rivals:
        """Вторые владельцы правил (`host.fw_rivals`). Служба хоста не ответила — `Rivals(None, None)` («не узнать»,
        не отказ чтения)."""

    @act
    @rule(ADMINS, via=ON_HOST)
    def enable(self) -> None:
        """Включить фильтр сразу, без пробы. Список пуст — `failed{why: no_address}`. Служба хоста таблицу не
        поставила — настройка возвращена, отказ общей формы."""

    @act
    @rule(ADMINS, via=ON_HOST)
    def disable(self, user: OsUser = "") -> Off:
        """Снять фильтр; NAT пользователей и постоянное правило входа из туннеля таблица держит дальше. Идущая проба снимается первой (событие итога —
        вариант `cancelled`). Настройка выключается и тогда, когда служба хоста таблицу без фильтра не поставила."""

    @act
    @rule(ADMINS, via=ON_HOST)
    def allow_add(self, entries: Entries) -> Added:
        """Добавить записи: добавление запереть не может — применяется сразу. При включённом фильтре таблица
        ставится и тогда, когда добавлять нечего. Запись не по форме — `failed{why: entry, entry, shape}`."""

    @act
    @rule(ADMINS, via=ON_HOST)
    def allow_remove(self, entries: Entries, seconds: TrialSeconds | None = None, user: OsUser = "") -> Removed:
        """Убрать записи. Из чата — сразу; с терминала при включённом фильтре — пробой на `seconds`
        (`None` — 180 с). Последний адрес при включённом фильтре — `failed{why: last_address}`; убирать нечего —
        `failed{why: absent}`."""

    @act
    @internal
    def ssh_port_put(self, port: Port) -> Port:
        """Порт входа, который держит таблица (своя настройка `app.network.ssh_port`); ответ — прежний. Таблица
        переставляется этим же вызовом; служба хоста не поставила — отказ общей формы, а настройка возвращена, если
        sshd на названном порту не слушает (шаг вперёд — ничего не изменилось). Слушает (а порт sshd не узнать —
        его уже держит правило входа из туннеля принятой таблицы) — настройка остаётся им: это возврат после
        отказа sshd или следование за sshd, таблицу доведёт сверка. Зовёт `sshaccess`."""


class Table(Protocol):
    """Таблица файервола хоста и пробы входа. Исполняет только сервер."""

    @read
    @rule(ADMINS)
    def table(self) -> HostTable:
        """Таблица на хосте (`fw.host_state`, `fw.host_set(admin4)`). Служба хоста не ответила — отказ, а не
        «таблицы нет»."""

    @read
    @rule(ADMINS, via=TERMINAL)
    def preview(self, allow: Entries | None = None, filter: bool | None = None) -> Plan:
        """Что встанет при таком списке и таком фильтре (`None` — как сейчас; текст — `fw.host_render`); ничего не
        меняет. Запись не по форме — `failed{why: entry}`."""

    @read
    @rule(ADMINS)
    def trial(self) -> Trial | None:
        """Идущая проба; `None` — пробы нет. Мгновенная."""

    @read
    @rule(ADMINS)
    def last(self) -> TrialEnd | None:
        """Чем кончилась последняя проба. Мгновенная."""

    @read
    @internal
    def relay(self) -> Relay:
        """Пересылка хвоста UDP гостевой зоны (`fw.host_relay`) — резерву: проверка зоны в фазе пересылки."""

    @act
    @rule(ADMINS, via=TERMINAL)
    def sync(self) -> Synced:
        """Сверить таблицу с тем, что должно стоять, и переставить при расхождении: переставлена — `applied` (фильтр
        включён) или `nat` (выключен: таблица без фильтра), совпала — `ok` при любом положении фильтра. Факт не
        узнать — отказ службы хоста той операции, что не ответила; служба хоста не поставила — отказ общей формы.
        Зовут: такт, терминал, `slots` (порт «фильтр обновить»: порт линка и карантин сопряжения — сразу)."""

    @act
    @rule(ADMINS, via=TERMINAL)
    def open_ports_put(self, tcp: list[Port], udp: list[Port]) -> Synced:
        """Прочие открытые порты хоста — оба списка целиком (свои настройки); таблица переставляется этим же
        вызовом."""

    @act
    @rule(ADMINS, via=TERMINAL)
    def trial_start(self, allow: Entries, seconds: TrialSeconds, user: OsUser = "") -> Trial:
        """Начать пробу: таблица с фильтром и списком `allow` — в ядро на срок (`fw.host_try`). Проба уже идёт —
        `failed{why: trial_running}`. У службы хоста ещё нет принятой таблицы — сначала сверка. Прошлая проба с
        несказанным итогом закрывается первой (её событие — раньше начала новой). Событие
        `evt_firewall_applied_unconfirmed`."""

    @act
    @rule(ADMINS, via=ON_HOST)
    def confirm(self, trial: TrialId) -> TrialEnd:
        """Подтвердить идущую пробу: настройки записаны, таблица принята. Пробы с этим номером нет — `failed{why:
        trial_gone, outcome}`. Срок вышел или проба оборвана — ответ с её итогом. Список в настройках за время пробы
        правили — итог `cut`. Служба хоста таблицу не приняла — `failed{why: not_accepted}`, проба идёт дальше."""

    @act
    @rule(ADMINS, via=ON_HOST)
    def rollback(self, trial: TrialId, user: OsUser = "") -> TrialEnd:
        """«Откатить сейчас». Проба с этим номером уже кончилась — её итог, и ничего не откатывается. Проб не было —
        `failed{why: trial_gone}`."""


class Api(Inbound, Table, Protocol):
    """Договор `firewall` сервера."""


_INBOUND: Final = frozenset({"filter", "enabled", "resolved", "rivals", "enable", "disable", "allow_add", "allow_remove",
                           "ssh_port_put"})
_TABLE: Final = frozenset({"table", "preview", "trial", "last", "relay", "sync", "open_ports_put", "trial_start",
                           "confirm", "rollback"})
SERVED: Final = {"server": _INBOUND | _TABLE, "gateway": _INBOUND, "guest": frozenset()}
