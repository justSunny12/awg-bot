"""model.py — договор области шлюза: листовые типы проверок шлюза.

Один закрытый словарь кодов проверок и пояснений на всех производителей проверок (`gw.host`, `gw.lan`, `gw.svc`,
`gw.own`, `gw.sshaccess`), монитор (`gw.mon`), его хранилище и показ. Файл не импортирует ни одного модуля
`awgbot.agent.gw.*`: его берут модули области на любом уровне, и импорт отсюда всегда направлен вниз — договор
нижнего модуля не зависит от договора верхнего. Проверки по каналу серверу не едут: слова по кодам —
`render/gateway/checks.py`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Literal

from awgbot.proto.types import Max, Moment

Token = Annotated[str, Max(64)]                  # имя цепочки, набора, интерфейса, адрес, ядро — как пришло с хоста
Group = Literal["", "lan", "svc", "own", "ssh"]       # группа проверки; пусто — обвязка

CheckCode = Literal[
    # обвязка
    "guard", "ip_forward", "masq_isolation", "chains", "forward_policy", "unit", "uplink_policy", "uplink_masq",
    "client_masq", "router_masq",
    # маршруты и подсети
    "tg_route", "gh_route", "peer_nets",
    # линк, ядро, выход наружу
    "link", "module", "egress",
    # VPN-транзит
    "lists_script", "transit", "resolver", "upstream", "lan_table", "lists", "lan_traffic", "lan_dns", "own_lists",
    # SMB
    "smb_own", "smb_peers",
    # SSH
    "ssh_port", "ssh_filter",
]

# Код пояснения проверки. Данные — полями `Note`: `names` (что названо: цепочки, интерфейсы, подсети, ядра,
# домены, адреса), `number` (сколько, мс, с, из скольких), `since` (с какого момента).
NoteCode = Literal[
    "unread",            # хост не ответил на чтение (проверка `ok=None` либо `False` по правилу проверки)
    "off",               # функция выключена в обвязке (пересылка ядра выключена)
    "absent",            # таблицы, интерфейса, юнита или файла итога обвязки нет
    "subnet_missing", "subnet_unknown",          # маскарад и изоляция: подсеть пользователей (names) / не узнать
    "missing",           # чего-то нет: цепочек, правил, наборов, маршрутов, ядер (names / number)
    "foreign_drop",      # чужая политика пересылки DROP (names — политика)
    "disabled",          # автозапуск юнита выключен (names — юнит)
    "no_uplink",         # аплинка нет
    "other_iface",       # маскарад пользователей не на интерфейсе маршрута по умолчанию (names — интерфейс)
    "unconfirmed", "no_default_route", "no_gateway", "rule_extra", "outside_lan", "moved", "no_rule",
                         # маскарад к роутеру (names — адрес; moved — было, стало)
    "down", "never",     # линк опущен / рукопожатия не было
    "silent",            # молчит (names — кто, since — с какого момента)
    "all",               # модуль есть во всех ядрах (number — сколько)
    "by_traffic", "by_probe",                    # выход наружу доказан трафиком / пробой (number — мс)
    "first_tick",        # ждёт первого такта (счётчики локальной сети): не проверено ещё
    "old_script", "failed", "no_link", "stale_server", "pending", "rejected", "synced", "first",
                         # свои списки (number, names — домен; failed — код поломки в names; stale_server —
                         # since: когда правки ушли серверу); у `guard` `failed` — прогон юнита обвязки не
                         # удался (names — юнит)
    "unfilled",          # свои списки записаны, а набор адресов помощник не перестроил (последний полный список
                         # или правка — с предупреждением `fill_skipped`)
    "count",             # SMB: сколько серверов (number)
    "sshd_down",         # sshd не запущен (порт sshd узнан: слушателей нет)
    "not_on_port",       # таблица обвязки не на порту sshd (number — порт sshd)
    "no_filter_chain",   # фильтр включён, а цепочки `ssh_in` нет
    "unknown",           # пояснение, которого этот выпуск не знает (страховка показа)
]


@dataclass(frozen=True)
class Note:
    """Пояснение проверки: код и его данные."""
    code: NoteCode
    names: tuple[Token, ...] = ()
    number: int | None = None
    since: Moment | None = None


@dataclass(frozen=True)
class Check:
    """Проверка шлюза. `ok=None` — проверить нечем (не успех и не отказ); `off` — функция выключена (строка на
    экран не идёт); `heal` — обвязка перевыставится сама в ближайшие минуты (жёлтая, в счёт проблем не идёт)."""
    code: CheckCode
    ok: bool | None
    group: Group = ""
    off: bool = False
    heal: bool = False
    note: Note | None = None


__all__ = ["Check", "CheckCode", "Group", "Note", "NoteCode", "Token"]
