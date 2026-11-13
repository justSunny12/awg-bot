"""model.py — типы договора модуля routing (роль сервера).

Доступ через шлюзы: трафик устройств к адресам из списков уходит не напрямую,
а через шлюз. Включён ли он вообще, какой слот несёт трафик, кому разрешён и
на каких устройствах включён, личные списки адресов профилей.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.slots.model import SlotId
from awgbot.proto.types import Max, Min, Moment

Domain = Annotated[str, Min(1), Max(253)]
Domains = list[Domain]

Standing = Literal["alive", "dead", "unknown"]           # живость запасного слота по последним замерам


@dataclass(frozen=True)
class Standby:
    slot: SlotId
    standing: Standing


@dataclass(frozen=True)
class RoutingState:
    """`provisioned` — обвязка на сервере развёрнута; `enabled` — включён
    администратором; `working` — есть чем маршрутизировать (`why` — причина,
    когда нет); `active` — слот, несущий трафик (`None` — слотов нет);
    `virtual` — трафик несут шлюзы второго сервера; `switched_at` — когда
    трафик переложен в последний раз; `standby` — остальные слоты."""
    provisioned: bool
    enabled: bool
    working: bool
    why: Annotated[str, Max(200)]
    active: SlotId | None
    virtual: bool
    switched_at: Moment | None
    standby: list[Standby]


# Причина отказа адреса. Формат разобран до той же точности, что слова человеку: пусто после
# очистки (`empty`), имя не переводится в ASCII (`idna`), не «имя.зона» (`format`), недопустимые
# символы в метке (`chars`), зона — число (`zone`).
DomainWhy = Literal["format", "ip", "duplicate", "reserved", "too_long", "empty", "idna", "chars", "zone"]


@dataclass(frozen=True)
class DomainRefused:
    entry: Annotated[str, Max(253)]
    why: DomainWhy


@dataclass(frozen=True)
class DomainsAdded:
    """Разбор пачки адресов: `added` — что взято; `refused` — что нет и почему;
    `over_limit` — сколько не влезло в потолок списка (`limit`); из взятого
    `routed_now` направлено сразу, `routed_later` — при первом запросе устройства."""
    added: Domains
    refused: list[DomainRefused]
    over_limit: Annotated[int, Min(0)]
    limit: Annotated[int, Min(0)]
    routed_now: Annotated[int, Min(0)]
    routed_later: Annotated[int, Min(0)]


@dataclass(frozen=True)
class Tell:
    """Кому сказать о разрешении: владельцу профиля и держателям его переданных
    устройств. `devices` — сколько устройств адресата это затронуло."""
    to: ProfileId
    what: Literal["granted", "revoked"]
    profile: ProfileId
    devices: Annotated[int, Min(0)]


@dataclass(frozen=True)
class Counts:
    """Устройства субъекта с разрешённым доступом: свои непереданные и
    удерживаемые. Доступ у профиля включён ⇔ включён хоть на одном."""
    on: Annotated[int, Min(0)]
    total: Annotated[int, Min(0)]


@dataclass(frozen=True)
class DeviceSwitch:
    device: DeviceId
    on: bool


Label = Annotated[str, Max(64)]                          # имя устройства или профиля, как его видит человек


@dataclass(frozen=True)
class Shown:
    """Что о доступе видят экраны профиля: `visible` — профилю разрешён и функция работает
    (пункт и кнопка есть); `on`/`total` — устройств субъекта с включённым доступом и всего, как
    `Counts`; `ok` — строка «работает / сейчас не работает» по последнему замеру монитора
    (`None` — строки нет: доступ профилю не виден)."""
    visible: bool
    on: Annotated[int, Min(0)]
    total: Annotated[int, Min(0)]
    ok: bool | None


@dataclass(frozen=True)
class Switch:
    """Переключатель устройства субъекта на экране: свои непереданные, затем удерживаемые.
    `keyed` — ключ у сервера есть (устройство заводил бот); `owner` — владелец (у удерживаемого —
    чьё оно), `held` — устройство передано субъекту."""
    device: DeviceId
    name: Label
    on: bool
    keyed: bool
    owner: ProfileId
    held: bool


@dataclass(frozen=True)
class Lent:
    """Своё устройство профиля, переданное другому: доступом на нём управляет держатель."""
    device: DeviceId
    name: Label
    holder: ProfileId


@dataclass(frozen=True)
class Panel:
    """Раздел доступа профиля одним чтением: виден ли он (`Shown.visible`), переключатели
    субъекта, переданные другим, счёт устройств, личный список и живость канала по последнему
    замеру монитора (`link_ok`)."""
    visible: bool
    devices: list[Switch]
    lent: list[Lent]
    on: Annotated[int, Min(0)]
    total: Annotated[int, Min(0)]
    domains: Domains
    link_ok: bool


@dataclass(frozen=True)
class Grantable:
    """Профиль, которому администратор может разрешить доступ (служебного и своего нет):
    `allowed` — разрешение уже выдано."""
    profile: ProfileId
    name: Label
    allowed: bool


@dataclass(frozen=True)
class StandbyLine:
    """Запасной слот в строке шапки администратора: имя для человека, слот, живость."""
    name: Annotated[str, Max(200)]
    slot: SlotId
    state: Standing


@dataclass(frozen=True)
class AdminLine:
    """Строка доступа в шапке администратора: проходит ли трафик (`ok`), кто его несёт (имя для
    человека и слот; `active_slot` 0 — никто), несут ли шлюзы второго сервера, запасные слоты."""
    ok: bool
    active: Annotated[str, Max(200)]
    active_slot: Annotated[int, Min(0)]
    active_virtual: bool
    standby: list[StandbyLine]


@dataclass(frozen=True)
class AdminShown:
    """Доступ на главной администратора: виден ли ему (`visible`), строка «работает» (`ok`,
    `None` — нет) и сводка слотов (`line`, `None` — строки слотов нет: их нет или доступ не
    виден)."""
    visible: bool
    ok: bool | None
    line: AdminLine | None


@dataclass(frozen=True)
class Params:
    """«⚙️ Параметры» доступа: такт зонда (с), окно замеров и сколько в нём неудач делают слот
    недоступным, порог доступности (%), окно в минутах, зонд запасного (мин, 0 — каждый такт),
    автопереключение и его наименьший интервал (мин); общие списки — сколько записей, когда
    обновлялись (unix, `None` — ещё ни разу) и сколько секунд назад, период обновления (ч),
    сколько источников."""
    probe_seconds: Annotated[int, Min(0)]
    window: Annotated[int, Min(0)]
    need: Annotated[int, Min(0)]
    availability: Annotated[int, Min(0)]
    window_minutes: Annotated[int, Min(0)]
    standby_minutes: Annotated[int, Min(0)]
    failover: bool
    interval_minutes: Annotated[int, Min(0)]
    lists_count: Annotated[int, Min(0)]
    lists_updated_at: int | None
    lists_age_seconds: int | None
    lists_every_hours: Annotated[int, Min(0)]
    lists_sources: Annotated[int, Min(0)]


Verdict = Literal["ok", "path", "down"]


@dataclass(frozen=True)
class Probe:
    """Замер слота, несущего трафик, — сейчас и тем путём, которым ходят пользователи: трафик
    наружу проходит (`ok`), шлюз отвечает, а наружу через него не пройти (`path`), не отвечает
    (`down`). Слот (0 — трафик никто не несёт), его имя для человека (пусто — не узнать) и несут ли
    трафик шлюзы второго сервера (`virtual`: карточки у такого слота нет)."""
    verdict: Verdict
    slot: Annotated[int, Min(0)]
    name: Annotated[str, Max(256)]
    virtual: bool


# причины отказов `failed{why}`
NO_SLOT: Final = "no_slot"                               # такого слота нет
BUSY: Final = "busy"                                     # идёт автоматическое переключение — повторить через несколько секунд
NOT_ALLOWED: Final = "not_allowed"                       # владельцу устройства доступ не разрешён
GATEWAY: Final = "gateway"                               # устройство в слоте шлюза: ему доступ через шлюзы не включается
SCRIPT: Final = "script"                                 # скрипт обвязки отказал (`data.detail` — его ответ)
GUEST: Final = "guest"                                   # гостевой экземпляр: обвязкой и списками хоста сервера не управляет
