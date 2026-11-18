"""Стенд области «люди» снизу вверх и догадки о сборке модуля users — в одном месте.

Модули `users`, `devices`, `blocks` стоят на настоящих нижних: строки профиля ссылаются на участников
(`clients.participant_id`), строки устройств — на профили (`devices.client_id`), причины — на профили и
устройства, поэтому база стенда — схемы всех модулей стека, а нижние модули собраны своими сборками
(`access`, `identity` — по их `build.py`). Всё состояние стенд заводит операциями договоров: профиль —
`users.create` и предъявленным кодом (`identity.claim`), администратор — кодом «первый», устройство —
`devices.add`.

Что взято из договора: `users/api.py` (порт `Dependents` — перечень исполнений `Bind[tuple[Dependents, ...]]`
в порядке слоёв), нужды `users` от нижних (`identity.code_issue`, `code_drop`, `participant_drop`, `admin`,
`get`; `access.changed`), шаг старта `users.admin_profile` (`people.md` §3.9), исполнение порта
`identity.Profiled` — `users/serves.py::Profiled`.

По докстрокам `build.py` модулей: стенд, как настоящая сборка, после постановки портов исполняет шаги
старта модулей стека (обход ядра `kernel.starts.run`, порядок слоёв): служебный профиль заводит шаг
`users.service_profile`.

Догадки (сверены с `build.py` на стыке):
- `users/build.py::build(base, *, access, identity, dependents) -> Built[Api]`; `dependents` — `Bind`;
- `users/serves.py::Profiled(users_api)` — конструктор берёт исполнителя `Api` модуля;
- достройщик кода приглашения (`people/serves.py::Invites`, верхний модуль) на стенде заменён
  `InvitesStandIn`: профиль активируется `users.activate(target, participant)`, как его зовёт сценарий;
- без модуля `devices` порт `access.Owners` исполняет `ProfilesOnly` — профиль участника по
  `users.of_participant`, переданных устройств нет.

Догадки модулей выше — в `tests5/people/devices/_make.py` и `tests5/people/blocks/_make.py`.
"""
from __future__ import annotations

import base64
import contextlib
import dataclasses
import importlib
from pathlib import Path
from typing import Any, Callable, Iterator, Sequence

from awgbot.agent.access import api as access_api
from awgbot.agent.access.model import table
from awgbot.agent.identity import api as identity_api
from awgbot.agent.kernel.wiring import Base, Bind, Built
from awgbot.proto.errors import ApiError
from tests5.kit import DictConf, EventLog, FakeClock, ManualSched, fake, kernel_db, module_def

STACK = ("access", "identity", "users", "devices", "blocks")


def key(byte: int) -> str:
    """Ключ-заглушка формы WireGuard (base64 от 32 байт), собранный в коде."""
    return base64.b64encode(bytes([byte]) * 32).decode()


PSK = key(0xAB)


def ref(id_: Any, name: str) -> dict[str, object]:
    """Поле-ссылка события по каталогу (`proto/events_types.py`, виды `profile`, `device`, `participant`):
    номер и имя на момент события."""
    return {"id": int(id_), "name": name}


def why(e: Any) -> tuple[str, object]:
    """Код и причина отказа из `pytest.raises(ApiError)`."""
    return e.value.name, e.value.data.get("why")


# ── исполнения портов, которые на стенде заменены ────────────────────────────

class InvitesStandIn:
    """На месте `people/serves.py::Invites` (достройщик кода приглашения): активирует профиль."""

    def __init__(self, users: Any) -> None:
        self._users = users

    def __call__(self, claimed: Any) -> None:
        self._users.activate(claimed.target, claimed.participant)


class ProfilesOnly:
    """Порт `access.Owners` без модуля устройств: профиль участника, переданных устройств нет."""

    def __init__(self, users: Any) -> None:
        self._users = users

    def profile_of(self, participant: Any) -> tuple[Any, Any, str]:
        owned = self._users.of_participant(participant)
        return owned.own, owned.guest, owned.name

    def held(self, holder: Any) -> list[Any]:
        return []

    def device_owners(self, device: Any) -> tuple[Any, Any]:
        return None, None


class Journal:
    """Общий журнал вызовов нескольких подставных исполнений одного порта — порядок между ними."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, tuple[Any, ...]]] = []

    def port(self, proto: type, name: str, methods: Sequence[str]) -> Any:
        f = fake(proto, name)
        for m in methods:
            f.answer_with(m, self._rec(name, m))
        return f

    def _rec(self, name: str, method: str) -> Callable[..., None]:
        def record(**args: Any) -> None:                  # подставной сосед зовёт исход по именам аргументов
            self.calls.append((name, method, tuple(args.values())))
        return record

    def of(self, method: str) -> list[tuple[str, tuple[Any, ...]]]:
        return [(n, a) for n, m, a in self.calls if m == method]


def dependents_journal(names: Sequence[str] = ("devices", "blocks", "traffic", "subscription", "routing")
                       ) -> tuple[Journal, list[Any]]:
    """Подставные исполнения `users.Dependents` в порядке слоёв и их общий журнал."""
    from awgbot.agent.users import api as users_api
    j = Journal()
    return j, [j.port(users_api.Dependents, f"{n}.Dependents", ("profile_leaving",)) for n in names]


# ── стенд ────────────────────────────────────────────────────────────────────

@dataclasses.dataclass
class Layer:
    built: Built[Any]
    events: EventLog
    sched: ManualSched
    conf: DictConf


class People:
    """Стек модулей области до `upto` над одной временной базой, одними часами и одним актором.

    `dependents` — исполнения `users.Dependents` сверх тех, что дают собранные модули стека (они
    встают за ними); `lifecycle` — то же для `devices.Lifecycle`. Порты модулей выше `users` — у
    слоёв (`devices/_make.py`, `blocks/_make.py`)."""

    def __init__(self, tmp_path: str | Path, *, upto: str = "users", role: str = "server",
                 settings: dict[str, object] | None = None, dependents: Sequence[Any] = (),
                 lifecycle: Sequence[Any] = (), **ports: Any) -> None:
        self.names = STACK[:STACK.index(upto) + 1]
        self.role = role
        self.clock = FakeClock()
        self.kernel = kernel_db(Path(tmp_path) / "agent.db", tuple(module_def(m) for m in self.names))
        self._actor: list[str | None] = [None]
        self.layers: dict[str, Layer] = {}
        self._settings = dict(settings or {})
        self.extra_dependents = tuple(dependents)
        self.extra_lifecycle = tuple(lifecycle)
        self.ports = ports
        self.binds: dict[str, Bind[Any]] = {}
        self._build()

    # ── сборка ───────────────────────────────────────────────────────────────
    def base(self, name: str) -> Base:
        defn = module_def(name)
        declared = tuple(getattr(defn.model, "SETTINGS", ()))
        keys = {d.key for d in declared}
        conf = DictConf(declared, {k: v for k, v in self._settings.items() if k in keys})
        events = EventLog(name, kernel=self.kernel, strict=True)
        from awgbot.agent.roles import ORDER
        sched = ManualSched(name, role=self.role, order=tuple(ORDER["server"]))
        self.layers[name] = Layer(built=None, events=events, sched=sched, conf=conf)   # type: ignore[arg-type]
        return Base(role=self.role, kernel=self.kernel, clock=self.clock.clock, events=events, conf=conf,  # type: ignore[arg-type]
                    timer=sched.timer(), actor=lambda: self._actor[0], strict=True)

    def bind(self, name: str) -> Bind[Any]:
        place: Bind[Any] = Bind(name)
        self.binds[name] = place
        return place

    def _put(self, name: str, built: Built[Any]) -> None:
        layer = self.layers[name]
        layer.built = built
        layer.sched.add_all(built.jobs)
        self.kernel.on_commit(layer.sched.committed)

    def _build(self) -> None:
        from awgbot.agent.access import build as access_build
        from awgbot.agent.identity import build as identity_build
        apis = {m: importlib.import_module(f"awgbot.agent.{m}.api").Api for m in self.names}
        access = access_build.build(self.base("access"), rules=dict(table(apis)), actors=self.bind("access.actors"),
                                    owners=self.bind("access.owners"), fence=self.bind("access.fence"))
        self._put("access", _own(access))
        identity = identity_build.build(self.base("identity"), access=self.access,
                                        completes={"profile": self.bind("identity.completes.profile"),
                                                   "holder": self.bind("identity.completes.holder")},
                                        profiled=self.bind("identity.profiled"),
                                        peer_named=self.bind("identity.peer_named"))
        self._put("identity", _own(identity))
        self._put("users", _own(build_users(self)))
        if "devices" in self.names:
            from tests5.people.devices import _make as devices_make
            self._put("devices", _own(devices_make.build_devices(self)))
        if "blocks" in self.names:
            from tests5.people.blocks import _make as blocks_make
            self._put("blocks", _own(blocks_make.build_blocks(self)))
        self._seal()
        # Как настоящая сборка: после того как порты поставлены, шаги старта всех модулей стека — обходом
        # ядра в порядке слоёв (служебный профиль заводит шаг `users.service_profile`).
        from awgbot.agent.kernel import starts as kernel_starts
        kernel_starts.run([self.layers[m].built for m in self.names], after_listen=False)

    def _seal(self) -> None:
        from awgbot.agent.access import serves as access_serves
        from awgbot.agent.identity import serves as identity_serves
        b = self.binds
        b["access.actors"].put(identity_serves.Actors(self.identity))
        b["access.fence"].put(access_serves.NoFence())
        b["identity.peer_named"].put(identity_serves.NoPeer())
        b["identity.completes.profile"].put(InvitesStandIn(self.users))
        b["identity.profiled"].put(users_profiled(self.users))
        dependents: list[Any] = []
        if "devices" in self.names:
            from tests5.people.devices import _make as devices_make
            devices_make.seal_devices(self, dependents)
        else:
            b["access.owners"].put(ProfilesOnly(self.users))
            b["identity.completes.holder"].put(identity_serves.NoCompletes())
        if "blocks" in self.names:
            from tests5.people.blocks import _make as blocks_make
            blocks_make.seal_blocks(self, dependents)
        b["users.dependents"].put(tuple(dependents) + self.extra_dependents)
        if "devices" in self.names:
            from tests5.people.devices import _make as devices_make
            devices_make.seal_lifecycle(self)

    # ── чтения теста ─────────────────────────────────────────────────────────
    def api(self, name: str) -> Any:
        return self.layers[name].built.api

    @property
    def access(self) -> Any:
        return self.api("access")

    @property
    def identity(self) -> Any:
        return self.api("identity")

    @property
    def users(self) -> Any:
        return self.api("users")

    @property
    def devices(self) -> Any:
        return self.api("devices")

    @property
    def blocks(self) -> Any:
        return self.api("blocks")

    def events(self, name: str) -> EventLog:
        return self.layers[name].events

    def sched(self, name: str) -> ManualSched:
        return self.layers[name].sched

    def start(self, name: str) -> tuple[str, ...]:
        ran: list[str] = []
        for step in self.layers[name].built.starts:
            step.run()
            ran.append(step.name)
        return tuple(ran)

    def signals(self) -> list[Any]:
        """Сигналы `sig_access_changed` (их выпускает `access.changed`)."""
        return list(self.events("access").signalled)

    # ── актор ────────────────────────────────────────────────────────────────
    @contextlib.contextmanager
    def as_(self, actor: str | int | None) -> Iterator[None]:
        prev = self._actor[0]
        self._actor[0] = f"telegram:{actor}" if isinstance(actor, int) else actor
        try:
            yield
        finally:
            self._actor[0] = prev

    # ── люди операциями договора ─────────────────────────────────────────────
    def admin(self, tg: int = 1) -> Any:
        """Назначенный администратор (код «первый», предъявлен из Telegram) и его профиль."""
        with self.as_("cli:root"):
            code = self.identity.admin_code("first").code
        with self.as_(tg):
            self.identity.claim(code, "", "")
        return self.users.admin_ensure().id

    def user(self, tg: int, name: str = "Ann", limit: int = 0) -> Any:
        """Активный профиль владельца с аккаунтом `telegram:<tg>`; ответ — номер профиля."""
        created = self.users.create(name, limit)
        with self.as_(tg):
            self.identity.claim(created.invite.code, "", "")
        return created.profile.id

    def participant_of(self, profile: Any) -> Any:
        return self.users.get(profile).participant


def _own(made: Any) -> Built[Any]:
    return made[0] if isinstance(made, tuple) else made


def build_users(stack: People) -> Any:
    """Догадка: подпись сборки `users`."""
    from awgbot.agent.users import build as users_build
    return users_build.build(stack.base("users"), access=stack.access, identity=stack.identity,
                             dependents=stack.bind("users.dependents"))


def users_profiled(users: Any) -> Any:
    """Догадка: исполнение `identity.Profiled` — `users/serves.py::Profiled(users_api)`."""
    from awgbot.agent.users import serves as users_serves
    return users_serves.Profiled(users)


def refused(fn: Callable[[], Any]) -> tuple[str, object]:
    """Отказ операции кодом и причиной (без `pytest.raises` в местах, где он неудобен)."""
    try:
        fn()
    except ApiError as e:
        return e.name, e.data.get("why")
    raise AssertionError("операция не отказала")


_ = (access_api, identity_api)

__all__ = ["InvitesStandIn", "Journal", "PSK", "People", "ProfilesOnly", "build_users", "dependents_journal", "key",
           "ref", "refused", "users_profiled", "why"]
