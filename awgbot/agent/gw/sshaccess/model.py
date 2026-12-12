"""model.py — типы своего договора gw.sshaccess. Порт, владелец конфига sshd, фильтр и список входа — типы общих
договоров `sshaccess.model` и `firewall.model`: модуль исполняет `sshaccess.api.Api` целиком и
`firewall.api.Inbound` (половину «вход»); здесь — только то, чего у сервера нет.

Различия стороны шлюза (на экран не выходят): порт — факт sshd (конфигом может владеть OMV), таблица обвязки
следует за портом sshd всегда, и при выключенном фильтре;
пересекающиеся записи схлопываются в покрывающую сеть внутри семейства (IPv4, IPv6); фильтр включается
перевыставлением обвязки (`failed{why: old_plumbing}` — таблица последнего обхода без цепочки `ssh_in`;
`failed{why: no_plumbing}` — таблицы обвязки нет вовсе; `failed{why: timeout, on}` — файл записан, фильтр сменится, когда обвязка доработает); `sshd_down` — sshd не
запущен, менять порт нечему. Коды — в договорах сервера (`sshaccess.model.SSHD_DOWN`, `firewall.model.OLD_PLUMBING`, `NO_PLUMBING`, `TIMEOUT`,
`APPLYING`).

Вход на sshd шлюза (правила таблицы — шапка раздела шлюза `core/fw/model.py`): из туннеля — при любом
положении фильтра устройства администратора (присланные и `admin_extra`) на все порты, сервер по линку и туннельные
адреса своего списка (`firewall.resolved().tunnel4`: записи и адреса имён целиком внутри подсетей туннеля — подсети
пользователей сервера и /30 линка) — на порт sshd, прочее из туннеля — отказ (слияние списков);
снаружи при включённом фильтре — для IPv4 и IPv6: локальная сеть всегда (`lan4`; `lan6` — префиксы IPv6
сегмента внешнего интерфейса и `fe80::/10`, `fc00::/7`), подсети других шлюзов и сервер (IPv4), адреса списка
(`ssh_allow4`), прочее — отказ. Список принимает записи IPv4 и имена; имена разрешаются только в
адреса IPv4 (ответы AAAA отбрасываются), по IPv6 к SSH не пускается никто.

Порт sshd — три положения (`sshaccess.model.PortFact.sshd`): `listening` — sshd слушает (`PortFact.listening`
непусто); `stopped` — не запущен (`sshd_down`); `unknown` — не удалось узнать (служба хоста не ответила или чтение
слушателей отказало; `PortFact.why` — отказ). «Не удалось узнать» — не «не запущен»: панель называет его своими
словами, проверка `ssh_port` — `ok=None` с пояснением `unread` (группа `ssh`: в счёт проблем не идёт),
`firewall.env`, отметка `port_seen` и таблица обвязки не трогаются, события нет; `sshaccess.port_change` — отказ
службы хоста общей формы, не `sshd_down`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.firewall.model import Entry, NetAny
from awgbot.agent.sshaccess.model import OwnerKind
from awgbot.proto.types import Addr4, Max, Min, Net4, Port


# вид обвязки по таблице последнего обхода: `new` — есть цепочка `ssh_in`; `old` — таблица есть, цепочки нет
# (старого образца); `none` — таблицы нет (обвязку сняли)
PlumbingKind = Literal["new", "old", "none"]


@dataclass(frozen=True)
class Always:
    """Откуда SSH на шлюз открыт всегда, мимо фильтра: устройства администратора (из документа сервера и сверх
    них), сервер (хост из конфига линка), локальная сеть (подсети IPv4 — `lan`; префиксы IPv6 сегмента и локальные
    диапазоны `fe80::/10`, `fc00::/7` — `lan6`) и подсети других шлюзов; вид обвязки (`PlumbingKind`); число правил файервола OMV. Туннельные адреса своего списка (к sshd из туннеля — всегда) —
    `firewall.resolved().tunnel4`."""
    admin_ips: tuple[Addr4, ...]
    admin_extra: tuple[NetAny, ...]
    server: Annotated[str, Max(253)]
    lan: tuple[Net4, ...]
    lan6: tuple[NetAny, ...]
    peer_nets: tuple[Net4, ...]
    plumbing: PlumbingKind
    omv_rules: Annotated[int, Min(0)]


@dataclass(frozen=True)
class Saved:
    """Что из SSH-доступа едет в копию настроек шлюза на сервере (порт — факт устройства, адреса имён — факт
    резолвера: не едут)."""
    admin_extra: tuple[NetAny, ...]
    filter: bool
    allow: tuple[Entry, ...]


@dataclass(frozen=True)
class Followed:
    """Таблица обвязки последовала за портом sshd: был, стал, удалось ли, кто владеет конфигом sshd (`None` — не
    узнать: служба хоста не ответила; это не «никто» — `none`)."""
    before: Port
    after: Port
    ok: bool
    owner: OwnerKind | None


RESOLVE_S: Final = 3                             # разрешение имени списка входа — не дольше (адреса IPv4 и IPv6)
OWNER_CACHE_S: Final = 600                       # владелец конфига sshd помнится столько
SETTINGS: Final = ()

__all__ = ["Always", "Followed", "OWNER_CACHE_S", "RESOLVE_S", "SETTINGS", "Saved"]
