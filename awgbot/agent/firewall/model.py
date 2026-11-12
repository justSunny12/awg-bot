"""model.py — типы договора модуля firewall.

Фильтр входа хоста: кому снаружи открыт SSH. Список входа — адреса, сети и
имена хостов; имена резолвятся при постановке таблицы. Таблицу ставит и
держит служба хоста; что в ней должно быть, решает этот модуль.

Проба — способ включить фильтр или сузить список так, чтобы ошибка в адресах
не заперла сервер: пробная таблица стоит срок, настройки при этом не
меняются. Исходов четыре: подтверждена, отменена человеком, срок вышел,
оборвана другой постановкой таблицы.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.proto.types import Addr4, Max, Min, Moment, Port

# срок пробы, с — те же пределы, что принимает служба хоста (сверяет тест договора)
TRY_MIN: Final = 30
TRY_MAX: Final = 900
ADMIN_SET: Final = "admin4"                              # набор устройств администратора (имя — у службы хоста)

Entry = Annotated[str, Min(1), Max(253)]                 # адрес, сеть или имя хоста
Entries = Annotated[list[Entry], Max(64)]
UserName = Annotated[str, Max(32)]                       # кто под sudo в терминале — только для слов итога
TrialSeconds = Annotated[int, Min(TRY_MIN), Max(TRY_MAX)]
TrialId = Annotated[int, Min(0)]                         # 0 — идущая, какая есть
TableText = Annotated[str, Max(262_144)]
# прочие открытые порты — числа, как их назвал человек: что из них порт (1…65535, без повторов), решает
# сборка таблицы, а в настройках они лежат, как записаны
OpenPorts = list[int]

Channel = Literal["terminal", "chat", "api"]             # откуда действие: по актору вызова
Outcome = Literal["confirmed", "rolled", "expired", "cut"]
TrialKind = Literal["on", "list"]                        # проба включает фильтр / меняет список при включённом
Synced = Literal["ok", "applied", "nat"]                 # сверка: совпало / таблица переставлена / переставлен только NAT


@dataclass(frozen=True)
class By:
    channel: Channel
    user: UserName


@dataclass(frozen=True)
class FwState:
    enabled: bool                                        # фильтр включён в настройках
    present: bool                                        # таблица стоит в ядре
    in_file: bool                                        # файл таблицы совпадает с тем, что должно стоять
    allow: list[Entry]                                   # список входа из настроек
    allow4: list[str]                                    # что из него встало: адреса и сети IPv4
    allow6: list[str]
    unresolved: list[Entry]                              # имена, которые не резолвятся
    held: list[Entry]                                    # прежние адреса имён, удержанные до резолва
    ssh_port: Port
    admin_addrs: list[Addr4]                             # устройства администратора: вход из туннеля
    nat: bool                                            # таблица держит NAT пользователей
    trial_left_s: Annotated[int, Min(0)]                 # сколько осталось идущей пробе; 0 — пробы нет
    ufw: bool                                            # рядом стоит второй владелец правил
    firewalld: bool
    tunnel_nets4: list[str]                              # подсети туннеля
    udp_ports: list[Port]                                # порты AWG: интерфейсы сервера и линки шлюзов
    open_tcp: list[Port]                                 # прочие открытые порты хоста — как их берёт таблица
    open_udp: list[Port]
    admins: list[Addr4]                                  # устройства администратора — и при выключенном фильтре
    admins_live: list[str] | None                        # они же в ядре; None — таблицы или набора нет


@dataclass(frozen=True)
class Preview:
    """Что встанет, если применить: итог по спискам и текст таблицы."""
    allow4: list[str]
    allow6: list[str]
    unresolved: list[Entry]
    filter: bool
    table: TableText
    ssh_port: Port
    admin_addrs: list[Addr4]                             # устройства администратора: только с фильтром
    tunnel_nets4: list[str]
    udp_ports: list[Port]


@dataclass(frozen=True)
class Trial:
    """Идущая проба. `was` — список до пробы (`None` — фильтра не было, вход был
    открыт всем); `msg` — сообщение о начале пробы у клиента (0 — не названо)."""
    id: Annotated[int, Min(1)]
    kind: TrialKind
    allow: list[Entry]
    was: list[Entry] | None
    seconds: TrialSeconds
    until: Moment
    by: By
    msg: Annotated[int, Min(0)]


@dataclass(frozen=True)
class TrialEnd:
    """Кончившаяся проба. `now` — что действует по настройкам на её конец (`None` —
    фильтр выключен): итог говорит «вернулось» по факту. `ended_by` — кто снял
    её своим действием; `told` — итог уже сообщён. `until` — её срок: к нему она
    кончилась бы сама; снятая раньше кончилась не позже него."""
    id: Annotated[int, Min(1)]
    outcome: Outcome
    kind: TrialKind
    allow: list[Entry]
    was: list[Entry] | None
    now: list[Entry] | None
    by: By
    ended_by: By | None
    msg: Annotated[int, Min(0)]
    told: bool
    until: Moment


@dataclass(frozen=True)
class RolledBack:
    """Ответ «откатить сейчас». `fresh` — итог ещё никто не получил, и сообщить его
    должен вызывающий: проба кончилась этим вызовом либо кончилась раньше без
    свидетелей (её сняла постановка таблицы, такт не успел). Иначе `end` — прежний
    итог, уже сообщённый, и ничего не откатывалось."""
    end: TrialEnd
    fresh: bool


@dataclass(frozen=True)
class HostRefusal:
    """Отказ службы хоста: какая её операция (`op`), вид отказа (`code`),
    причина (`why`) и её слова (`detail` — команда и хвост вывода)."""
    op: Annotated[str, Max(32)]
    code: Annotated[str, Max(32)]
    why: Annotated[str, Max(64)]
    detail: Annotated[str, Max(1000)]


@dataclass(frozen=True)
class Off:
    """Фильтр выключен в настройках. `trial` — проба, снятая вместе с ним (её итог
    сообщает вызывающий); `refused` — служба хоста таблицу без фильтра не
    поставила: форму доставит сверка."""
    trial: TrialEnd | None
    refused: HostRefusal | None = None


@dataclass(frozen=True)
class Added:
    """Записи добавлены в список: `entries` — что добавлено; `refused` — служба
    хоста таблицу не поставила (настройка записана, таблицу доставит сверка)."""
    entries: list[Entry]
    refused: HostRefusal | None = None


@dataclass(frozen=True)
class Removed:
    """Адреса убраны из списка: `allow` — что осталось; `trial` — убраны пробой
    (терминал и ключ API при включённом фильтре), настройки изменятся при
    подтверждении."""
    allow: list[Entry]
    trial: Trial | None


# причины отказов `failed{why}`
NO_ADDRESS: Final = "no_address"                         # включить нельзя: список пуст — фильтр открыл бы вход всем
LAST_ADDRESS: Final = "last_address"                     # убрать нельзя: это последний адрес при включённом фильтре
ABSENT: Final = "absent"                                 # убирать нечего: таких записей в списке нет
ENTRY: Final = "entry"                                   # запись не адрес, не сеть и не имя (`data.entry`)
TRIAL_RUNNING: Final = "trial_running"                   # проба уже идёт
TRIAL_GONE: Final = "trial_gone"                         # пробы с этим номером нет (`data.outcome` — чем кончилась, если была)
NOT_ACCEPTED: Final = "not_accepted"                     # служба хоста таблицу не приняла: проба идёт дальше
