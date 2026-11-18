"""model.py — типы договора модуля access: идентификаторы области людей, роли, «кто действует»,
правило операции и пометка, которой договор модуля объявляет правило рядом с операцией.

Правило операции объявляет договор её модуля — пометкой `@rule(...)` (или `@internal`) на методе
`Api`, под пометкой вида `@read`/`@act` (`proto/ops.py`). Модуль прав правил не перечисляет:
сборка роли собирает таблицу из договоров (`table`) и отдаёт её исполнителю `access` и проводу
агента (`agent/serve.py`: классы клиентов операции выводятся из `Rule.via`). Операция без
пометки в таблицу не попадает — сборка отказывает (`RuleMissing`): открыть операцию, не назвав
её прав, нельзя; пометка, не сходящаяся с подписью, — `RuleWrong`.

Модуль не импортирует ни одного модуля агента: импортировать этот договор вправе любой модуль
агента и бот (`access` — нижний слой: типы и механизм проверки).
"""
from __future__ import annotations

import inspect
from dataclasses import dataclass
from typing import Annotated, Callable, Final, Literal, Mapping, TypeVar

from awgbot.proto.ops import kind_of, ops_of
from awgbot.proto.types import Actor, Max, Min

# ── идентификаторы области людей ─────────────────────────────────────────────
ParticipantId = Annotated[int, Min(1)]
ProfileId = Annotated[int, Min(1)]
DeviceId = Annotated[int, Min(1)]
DeviceSet = Annotated[list[DeviceId], Max(4096)]          # набор устройств аргументом (сверки, слияние копий)
Name = Annotated[str, Max(128)]

# ── роли ─────────────────────────────────────────────────────────────────────
# Хранятся роли без профиля (`admin`, `peer_admin` — у участника); `user` и `holder` выводятся:
# участник со своим профилем — пользователь; участник, которому переданы устройства, — держатель.
# `adapter` — роль актора `adapter:<имя>` (цикл интерфейса действует от себя, а не от человека:
# подписка очереди, желаемое Telegram, части интерфейса, сверка имён аккаунтов, отметка доставки);
# её даёт префикс актора, участника у такого актора нет.
StoredRole = Literal["admin", "peer_admin"]
RoleName = Literal["admin", "peer_admin", "user", "holder", "adapter"]
Roles = frozenset[RoleName]

NOBODY: Final[Roles] = frozenset()                                  # никому с провода
EVERYONE: Final[Roles] = frozenset({"admin", "peer_admin", "user", "holder"})   # любой, у кого есть участник
ADMINS: Final[Roles] = frozenset({"admin"})
STAFF: Final[Roles] = frozenset({"admin", "peer_admin"})
USERS: Final[Roles] = frozenset({"admin", "user"})                  # администратор и владелец профиля
HANDS: Final[Roles] = frozenset({"admin", "user", "holder"})        # и держатель переданного устройства
ADAPTERS: Final[Roles] = frozenset({"adapter"})                     # цикл интерфейса (актор `adapter:<имя>`)

# ── поставщики (вход операции) ───────────────────────────────────────────────
# `telegram` — класс клиента `bot` слушателя агента; `cli` — терминал хоста (`cli:root`). Соответствие —
# `agent/serve.py::VIA_CLASSES`. Ни правило, ни участник к Telegram не привязаны: иной способ входа (второй
# интерфейс) — новое значение `Via` и `identity.model.Provider` со своим префиксом актора, без новых полей.
Via = Literal["telegram", "cli"]
Vias = frozenset[Via]

ANY: Final[Vias] = frozenset()                                      # только у чтений: через любого
CHAT: Final[Vias] = frozenset({"telegram"})                         # только из чата бота
TERMINAL: Final[Vias] = frozenset({"cli"})                          # только с терминала этого хоста
ON_HOST: Final[Vias] = frozenset({"telegram", "cli"})               # из чата и с терминала этого хоста

# ── цель ─────────────────────────────────────────────────────────────────────
# Чья цель: `none` — цель не нужна; `profile` — профиль аргумента свой; `self` — свой или свой
# профиль-держатель; `donor` — свой, свой профиль-держатель либо профиль-владелец устройства,
# переданного актору (только у узких чтений, которые держатель видел и раньше: почему закрыт
# доступ на переданном и статус подписки владельца — `blocks.profile`, `subscription.owner_terms`);
# `device` — устройство аргумента своё или переданное; `owned` — устройство своего профиля
# (держателю переданного так нельзя).
Owning = Literal["none", "profile", "self", "donor", "device", "owned"]
TargetKind = Literal["", "profile", "device", "slot"]               # вид цели в журнале действий; новые виды — сюда


@dataclass(frozen=True)
class Rule:
    """Права на одну операцию.

    `roles` — кому можно; пусто без `anyone` — никому с провода (операцию зовут модули агента в
    своём процессе: `@internal`). `anyone` — и актору без ролей и без участника. Роли `admin`,
    `peer_admin` и `adapter` цель не доказывают, только если операцию открывает им сама эта роль
    (названа в `roles`); прошёл другой ролью — цель доказывается по ней. `owning`, `arg` —
    правило владения и имя аргумента с номером цели. `via` — через кого операция доступна: у
    действия обязателен (пустой — `RuleWrong`), у чтения пустой — через любого. `target` — вид
    цели для журнала действий (аргумент — тот же `arg`). `unclaimed` — открыта терминалу хоста
    (`cli:root`), пока роли `admin` нет ни у кого. `fenced` — действие исполняется и на сервере,
    лишённом кворума; прочим действиям такой сервер отказывает до тела. Чтений `fenced` не
    касается."""
    roles: Roles = NOBODY
    anyone: bool = False
    unclaimed: bool = False
    fenced: bool = False
    owning: Owning = "none"
    arg: str = ""
    via: Vias = ANY
    target: TargetKind = ""


class RuleMissing(TypeError):
    """У операции договора нет пометки правила — сборка такой договор не принимает."""


class RuleWrong(TypeError):
    """Пометка не сходится с подписью или видом операции: `arg` — не имя аргумента операции;
    `owning` или `target` без `arg`; `fenced` у чтения; `anyone` вместе с `roles`; у действия
    с провода (`roles` или `anyone`) пустой `via`; у `@internal` названы `via`, `unclaimed`,
    `fenced`, `owning` или `target`; `unclaimed` у действия без `cli` во входе (пустой вход
    чтения терминал включает)."""


F = TypeVar("F")                         # операция договора (метод `Api`)
_ATTR: Final = "__op_rule__"


def rule(roles: Roles = NOBODY, *, anyone: bool = False, unclaimed: bool = False, fenced: bool = False,
         owning: Owning = "none", arg: str = "", via: Vias = ANY, target: TargetKind = "") -> Callable[[F], F]:
    """Пометка правила на методе `Api`. Ставится под `@read`/`@act`:

        @act
        @rule(USERS, owning="owned", arg="device", via=CHAT, target="device")
        def rename(self, device: DeviceId, name: Name) -> Device: ...
    """
    made = Rule(roles=roles, anyone=anyone, unclaimed=unclaimed, fenced=fenced, owning=owning, arg=arg, via=via,
                target=target)

    def mark(fn: F) -> F:
        setattr(fn, _ATTR, made)
        return fn
    return mark


internal: Final = rule()                 # `@internal` — только модули агента в своём процессе


def rule_of(fn: object) -> Rule | None:
    """Правило операции; `None` — пометки нет."""
    found = getattr(fn, _ATTR, None)
    return found if isinstance(found, Rule) else None


def table(apis: Mapping[str, type]) -> Mapping[str, Rule]:
    """Таблица правил роли: `{"<модуль>.<операция>": Rule}` по договорам `apis` («имя модуля на
    проводе» → класс `Api`). Операция без пометки — `RuleMissing`; пометка, не сходящаяся с
    подписью или видом, — `RuleWrong`. Зовёт сборка роли первой строкой (`agent/roles.py`); итог —
    `Assembled.rules`: аргумент исполнителя `access` и провода агента."""
    out: dict[str, Rule] = {}
    for module, api in apis.items():
        for name, fn in ops_of(api, module).items():
            found = rule_of(fn)
            if found is None:
                raise RuleMissing(f"{module}.{name}")
            _check(module, name, fn, found, kind_of(fn))
            out[f"{module}.{name}"] = found
    return out


def _check(module: str, name: str, fn: object, found: Rule, kind: str) -> None:
    """Условия `RuleWrong` (перечень — в докстроке исключения); первое нарушенное — текстом
    исключения с именем «<модуль>.<операция>». Тело — у исполнителя."""
    op = f"{module}.{name}"
    wire = bool(found.roles) or found.anyone
    params = inspect.signature(fn).parameters if callable(fn) else {}
    if found.arg and (found.arg == "self" or found.arg not in params):
        raise RuleWrong(f"{op}: arg={found.arg!r} — не аргумент операции")
    if (found.owning != "none" or found.target) and not found.arg:
        raise RuleWrong(f"{op}: owning или target без arg")
    if found.fenced and kind != "act":
        raise RuleWrong(f"{op}: fenced у чтения")
    if found.anyone and found.roles:
        raise RuleWrong(f"{op}: anyone вместе с roles")
    if not wire and (found.via or found.unclaimed or found.fenced or found.owning != "none" or found.target):
        raise RuleWrong(f"{op}: у @internal названы вход, unclaimed, fenced или цель")
    if wire and kind == "act" and not found.via:
        raise RuleWrong(f"{op}: у действия с провода пустой via")
    # пустой вход у чтения — «через любого», терминал в том числе
    if found.unclaimed and found.via and "cli" not in found.via:
        raise RuleWrong(f"{op}: unclaimed без cli во входе")


@dataclass(frozen=True)
class HeldRef:
    """Переданное устройство и профиль его владельца."""
    device: DeviceId
    owner: ProfileId


Standing = Literal["active", "invited", "none"]


@dataclass(frozen=True)
class Who:
    """Кто действует в этом вызове. Актора без участника (посторонний) агент тоже называет:
    ролей и профиля у него нет. Актор цикла интерфейса (`adapter:<имя>`) — роль `adapter`,
    без участника и профиля."""
    actor: Actor
    participant: ParticipantId | None
    roles: list[RoleName]                # от широких прав к узким: admin, peer_admin, user, holder; adapter — один
    profile: ProfileId | None            # свой профиль (не профиль-держатель)
    holder: ProfileId | None             # профиль, которым он держит переданные устройства
    held: list[HeldRef]                  # переданные ему устройства и их владельцы
    name: Name                           # имя профиля, иначе подпись участника; пусто — назовёт показ
    state: Standing                      # `active` — свой профиль; `invited` — только держатель; `none` — ни того ни другого


# причины отказа `denied{why}` — в этом порядке их и проверяют
Denied = Literal["no_rule", "role", "via", "fenced", "owner"]
NO_RULE: Final = "no_rule"               # операции нет в таблице правил
ROLE: Final = "role"                     # нет нужной роли
VIA: Final = "via"                       # операция доступна через другого поставщика
FENCED: Final = "fenced"                 # сервер лишён кворума: действие вне разрешённых не исполняется
OWNER: Final = "owner"                   # цель чужая, несуществующая или не названа — одним словом
# `unavailable{why}`: лишён ли сервер кворума, узнать не удалось — действие не исполнено
Unavailable = Literal["fence"]
FENCE_UNREAD: Final = "fence"

__all__ = ["ADAPTERS", "ADMINS", "ANY", "CHAT", "DeviceId", "DeviceSet", "Denied", "EVERYONE", "FENCED",
           "FENCE_UNREAD", "HANDS", "HeldRef", "NOBODY", "NO_RULE", "Name", "ON_HOST", "OWNER", "Owning",
           "ParticipantId", "ProfileId", "ROLE", "RoleName", "Roles", "Rule", "RuleMissing", "RuleWrong",
           "STAFF", "Standing", "StoredRole", "TERMINAL", "TargetKind", "USERS", "Unavailable", "VIA", "Via", "Vias",
           "Who", "internal", "rule", "rule_of", "table"]
