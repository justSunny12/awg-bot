"""ops.py — исполнение договора модуля access: кто действует и что ему можно.

Роли актора собираются из двух мест: хранимые (`admin`, `peer_admin`) — у
участника его привязки, выведенные (`user`, `holder`) — из того, какие профили
у участника есть. Всё это читается одним снимком на проверку: роль по
участнику одного мгновения и профиль по участнику другого дали бы права,
которых не было ни в одно мгновение.

Порядок причин отказа — так, чтобы по причине нельзя было узнать больше, чем
«нельзя»:
- `no_rule` — первой: операция без записи закрыта всем, и кто бы ни спрашивал,
  слышит одно;
- `role` — раньше `via`: кто роли не имеет, не должен узнавать, что операция
  открыта кому-то через другого поставщика (что администратор с терминала её
  зовёт); `via` слышит только тот, у кого роль есть, — ему это и нужно знать,
  чтобы пойти правильным путём;
- `fenced` — после `via` и до разбора аргументов: о сервере без кворума слышит
  тот, кому действие иначе было бы можно, а годятся ли аргументы и чья цель, под
  ограждением не узнать;
- `owner` — последним и после разбора аргументов (это решает диспетчер): чужая,
  несуществующая и неназванная цель — одно слово.

Ограждение. Сервер, лишённый кворума, решений в базу не пишет, а тело действия
успело бы совершить своё на хосте — поэтому действию отказывают здесь, до тела,
кто бы ни звал: чат, терминал, ключ API. Исполняются только действия, которым
это разрешила запись политики (`Rule.fenced`); чтения не закрываются. Лишён ли
сервер кворума, модуль не знает сам — спрашивает порт сборки (`fenced`); порта
нет — сборка без пары серверов, ограждения в ней не бывает.
"""
from __future__ import annotations

import contextlib
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable, ContextManager, Final, Mapping, TypeGuard

from awgbot.agent.access.api import Owners
from awgbot.agent.access.model import FENCE_UNREAD, FENCED, NO_RULE, OWNER, ROLE, VIA, ProfileId, RoleName, Who
from awgbot.agent.access.policy import POLICY, STAFF, Rule
from awgbot.agent.identity import api as identity_api
from awgbot.agent.identity.model import Participant, Provider
from awgbot.agent.kernel.actor import call_actor
from awgbot.proto.errors import ApiError
from awgbot.proto.types import SHAPES, Actor

if TYPE_CHECKING:
    from awgbot.proto.dispatch import Op, Session       # диспетчер тянет транспорт — модулю нужны только имена типов

log = logging.getLogger("awgbot.agent")

# порядок ролей в ответе `whoami` — от широких прав к узким
_ROLE_ORDER: Final[tuple[RoleName, ...]] = ("admin", "peer_admin", "user", "holder")
_NAME_MAX: Final = 128                                   # как поле `Who.name`




def binding_of(actor: str | None) -> tuple[Provider, str] | None:
    """Привязка, по которой ищется участник актора: `telegram:<id>`,
    `cli:root`, `apikey:<id>`. Прочие (`guest:*`, `system:*`, не актор вовсе) —
    не люди со своей привязкой: участника и ролей у них нет."""
    if actor is None or not SHAPES[Actor](actor):
        return None
    provider, _, subject = actor.partition(":")
    if provider == "telegram":
        return "telegram", subject
    if provider == "cli":
        return "cli", subject
    if provider == "apikey":
        return "apikey", subject
    return None


def key_owner(identity: identity_api.Api) -> Callable[[str], str]:
    """Чей ключ API предъявлен в привете — для `Greeter(key_owner=…)`: актор
    ключа; неверный ключ — отказ модуля идентичности, привета нет."""
    def owner(key: str) -> str:
        return str(identity.apikey_verify(key).actor)
    return owner


def _denied(why: str) -> ApiError:
    return ApiError("denied", {"why": why})


def _whole(value: object) -> TypeGuard[int]:
    """Номер ресурса: целое, не булево, не меньше единицы."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


@dataclass(frozen=True)
class _Seen:
    """Актор глазами одного снимка: участник, его роли и профили."""
    participant: Participant | None
    roles: frozenset[RoleName]
    profile: ProfileId | None
    holder: ProfileId | None
    name: str


_NOBODY: Final = _Seen(None, frozenset(), None, None, "")


class Access:
    def __init__(self, *, identity: identity_api.Api, owners: Owners,
                 actor: Callable[[], str | None] = call_actor, policy: Mapping[str, Rule] = POLICY,
                 snapshot: Callable[[], ContextManager[None]] | None = None,
                 fenced: Callable[[], bool] | None = None) -> None:
        """`actor` — кто действует в текущем вызове (для `whoami`); `policy` —
        записи прав по операциям; `snapshot` — читающая транзакция ядра: под
        ней участник, его роли и профили одной проверки читаются одним
        состоянием базы. Без неё каждое чтение — своё. `fenced` — лишён ли
        сервер кворума сейчас (порт сборки к паре серверов); не назван — пары
        в сборке нет, действия по ограждению не проверяются."""
        self._identity: Final = identity
        self._owners: Final = owners
        self._actor: Final = actor
        self._policy: Final = policy
        self._snapshot: Final = snapshot
        self._fenced: Final = fenced

    def _scope(self) -> ContextManager[None]:
        return self._snapshot() if self._snapshot is not None else contextlib.nullcontext()

    def _look(self, actor: str | None) -> _Seen:
        """Участник актора и всё, что из него следует, — одним обращением к
        идентичности и одним к владению; зовётся под снимком."""
        bound = binding_of(actor)
        if bound is None:
            return _NOBODY
        participant = self._identity.of_binding(*bound)
        if participant is None:
            return _NOBODY
        own, holder, profile_name = self._owners.profile_of(participant.id)
        roles: set[RoleName] = set(participant.roles)
        if own is not None:
            roles.add("user")
        if holder is not None:
            roles.add("holder")
        return _Seen(participant, frozenset(roles), own, holder, profile_name or participant.name)

    # ── договор ──────────────────────────────────────────────────────────────
    def whoami(self) -> Who:
        actor = self._actor()
        if actor is None:
            raise _denied(ROLE)
        with self._scope():
            seen = self._look(actor)
            held = list(self._owners.held(seen.holder)) if seen.holder is not None else []
        return Who(actor=Actor(actor), participant=seen.participant.id if seen.participant is not None else None,
                   roles=[r for r in _ROLE_ORDER if r in seen.roles], profile=seen.profile, holder=seen.holder,
                   held=held, name=seen.name[:_NAME_MAX])

    # ── проверки диспетчера ──────────────────────────────────────────────────
    def authorize(self, session: "Session", actor: str | None, op: "Op") -> None:
        rule = self._policy.get(op.name)
        if rule is None:
            raise _denied(NO_RULE)
        if actor is None:
            raise _denied(ROLE)
        if not rule.anyone:
            if not rule.roles:
                raise _denied(ROLE)                      # для своих: с провода — никому, роли не смотрим
            with self._scope():
                roles = self._look(actor).roles
                # Установка без администратора: назначить его вправе root этого сервера — у его
                # привязки участника ещё нет, а значит и роли; кроме терминала так не входит никто.
                first = rule.unclaimed and actor == "cli:root" and self._identity.admin() is None
            if not roles & rule.roles and not first:
                raise _denied(ROLE)
        if rule.via and actor.partition(":")[0] not in rule.via:
            raise _denied(VIA)
        if self._fenced is not None and not rule.fenced and op.kind == "act":
            self._unfenced(op.name, self._fenced)

    @staticmethod
    def _unfenced(op: str, fenced: Callable[[], bool]) -> None:
        """Действие вне перечня политики идёт дальше, только если сервер кворума не лишён.
        Порт не ответил — действие тоже не исполняется: «не узнал» — не «не ограждён», а
        тело успело бы сделать на хосте то, что база под ограждением не запишет."""
        try:
            on = fenced()
        except Exception:                                # noqa: BLE001 — порт соседа: любой его сбой — «не узнал»
            log.exception("%s: ограждён ли сервер, прочитать не удалось — действие не исполнено", op)
            raise ApiError("unavailable", {"why": FENCE_UNREAD}) from None
        if on:
            raise _denied(FENCED)

    def authorize_args(self, session: "Session", actor: str | None, op: "Op", kwargs: Mapping[str, object]) -> None:
        rule = self._policy.get(op.name)
        if rule is None:
            raise _denied(NO_RULE)
        if rule.owning == "none":
            return
        # Цель без номера — отказ любому, администратору тоже: запись политики назвала
        # аргумент, которого операция не дала, и пропустить её — значит действовать вслепую.
        target = kwargs.get(rule.arg) if rule.arg else None
        if actor is None or not _whole(target):
            raise _denied(OWNER)
        with self._scope():
            seen = self._look(actor)
            # Цель не доказывает только тот, кому операцию открыла роль, которая от этого
            # освобождает: администратор второго сервера, прошедший операцию пользователем
            # этого, доказывает цель как пользователь.
            if seen.roles & STAFF & rule.roles:
                return
            if rule.owning == "profile":
                mine = seen.profile is not None and target == seen.profile
            elif rule.owning == "self":
                mine = target in (seen.profile, seen.holder)     # `None` не цель: номер уже проверен
            elif rule.owning == "device":
                owner, holder = self._owners.device_owners(target)
                mine = ((seen.profile is not None and owner == seen.profile)
                        or (seen.holder is not None and holder == seen.holder))
            elif rule.owning == "owned":
                owner, _holder = self._owners.device_owners(target)
                mine = seen.profile is not None and owner == seen.profile
            else:
                mine = False                             # правило, которого исполнитель не знает, не пропускает
        if not mine:
            raise _denied(OWNER)

    def target_of(self, op: str, kwargs: Mapping[str, object]) -> str:
        rule = self._policy.get(op)
        if rule is None or not rule.target or not rule.arg:
            return ""
        value = kwargs.get(rule.arg)
        return f"{rule.target}:{value}" if _whole(value) else ""
