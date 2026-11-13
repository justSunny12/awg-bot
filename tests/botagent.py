"""Бот над настоящим агентом в процессе — для тестов, которые собирают диспетчер роли.

`dispatcher_of(role, services)` — диспетчер роли «client», «guest» или «gateway»
(как у `routers_for`) над прежним слоем `services` и клиентом агента над его же
агентом: тот же диспетчер агента в процессе, класс вызывающего `bot`, что в
сборке процесса (`runtime/main/common.bot_agent`). Возможности сборки — по роли
(`ROLE_CAPS`; что они равны возможностям настоящих сборок, проверяет
tests/integration/test_bot_agent_roles.py), а сам диспетчер агента собирается при первом
вызове клиента: экрану, который к агенту не ходит, сборка ничего не стоит.
"""
from __future__ import annotations

import threading
from typing import Any, Callable, Mapping, Sequence

import pytest

from awgbot.bot.agent import AgentClient
from awgbot.bot.agent.client import ADAPTER
from awgbot.proto.hello import Welcome
from awgbot.proto.transport.base import BatchCall, Result

SERVER_CAPS = ("migration", "backups", "reserve", "slots")
ROLE_CAPS: dict[str, tuple[str, ...]] = {
    "client": SERVER_CAPS,
    "guest": SERVER_CAPS + ("guest",),
    "gateway": ("gateway",),
}


class Lazy:
    """Вызывающая сторона, которая собирает транспорт при первом вызове и сразу шлёт привет."""

    def __init__(self, build: Callable[[], Any]) -> None:
        self._build = build
        self._inner: Any = None
        self._lock = threading.Lock()                # вызовы клиента идут из нитей
        self.welcome: Welcome | None = None

    def _ready(self) -> Any:
        with self._lock:
            if self._inner is None:
                inner = self._build()
                self.welcome = inner.hello(adapter=ADAPTER)
                self._inner = inner
            return self._inner

    @property
    def via(self) -> str:
        return "agent"

    def call(self, method: str, params: Mapping[str, Any] | None = None, *, actor: str | None = None,
             idem: str | None = None, dl: int | None = None, fds: Sequence[int] = ()) -> Result:
        return self._ready().call(method, params, actor=actor, idem=idem, dl=dl, fds=fds)

    def call_batch(self, calls: Sequence[BatchCall], *, actor: str | None = None, dl: int | None = None) -> list[Any]:
        return self._ready().call_batch(calls, actor=actor, dl=dl)

    def hello(self, *, role: str = "", adapter: str = "") -> Welcome:
        self._ready()
        assert self.welcome is not None
        return self.welcome


def client_of(services, *, guest: bool = False) -> AgentClient:
    """Клиент агента над `services.agent`, как в сборке процесса (привет — сразу)."""
    from awgbot.agent import serve
    return AgentClient.connect(serve.inproc(services.agent, guest=guest))


def lazy_client(services, role: str) -> AgentClient:
    """Клиент агента роли `role` над `services.agent`: диспетчер агента — при первом вызове."""
    from awgbot.agent import serve
    return AgentClient(Lazy(lambda: serve.inproc(services.agent, guest=role == "guest")), ROLE_CAPS[role])


def access_of(services, role: str = "client"):
    """Охрана входа диспетчера роли `role` над `services` и клиентом агента над его агентом — та же
    сборка, что в `make_dispatcher`: тестам, которые зовут охрану напрямую, без диспетчера."""
    from awgbot.bot.routers import access_for
    return access_for(role, client_of(services, guest=role == "guest"), services)


def forget_access() -> None:
    """Чистое начало тесту: забыть всё, что процесс помнит о том, кто есть кто. Память «кто это» бота —
    сама (тест мог не собирать охрану входа, а с ней и подписку на точку агента); короткую память
    прежнего слоя об администраторе сбрасывает точка агента «состав доступа изменился»."""
    from awgbot.agent.access import api as access_api
    from awgbot.bot.agent import who
    who.cache.changed()
    access_api.changes().changed()


@pytest.fixture()
def followed_cache():
    """Память «кто это» бота — пустая и подписанная на точку агента той же привязкой, что делает
    сборка диспетчера: тестам, которые смотрят, что запись агента её сбросила, не собирая диспетчер.
    Подписка, которой до теста не было, после него снимается: следующий тест процесса не получает её
    даром (модуль теста берёт фикстуру именем: `followed_cache = botagent.followed_cache`)."""
    from awgbot.agent.access import api as access_api
    from awgbot.bot.agent import who
    point = access_api.changes()
    had = who.cache.changed in point._listeners
    forget_access()
    who.follow(point)
    yield who.cache
    if not had:
        point.unsubscribe(who.cache.changed)
    forget_access()


class Thin:
    """Обработчик, переведённый на клиента агента, позванный напрямую — как его позвал бы диспетчер
    роли `role`: область актора `telegram:<uid>` (ключ действия — `key`), в данных — клиент агента
    над `services.agent`, ответ «кто я», хранилище бота и, для моста к прежним экранам, сервисы и
    профиль прежнего вида `client`. Аргументы, которых обработчик просит по имени из данных
    (`agent`, `who`, `store`), подставляются; прочие — как переданы."""

    def __init__(self, services, uid: int, client: Any = None, role: str = "client") -> None:
        from awgbot.bot import store
        self.services, self.uid, self.client, self.role = services, int(uid), client, role
        self.agent = client_of(services, guest=role == "guest")
        self.store = store.of(services)
        self.who: Any = None

    async def __call__(self, handler: Callable[..., Any], *args: Any, key: str | None = None, **kw: Any) -> Any:
        import inspect

        from awgbot.bot.agent import scope
        from awgbot.bot.screens.bridge import Bridge
        with scope(f"telegram:{self.uid}", key):
            if self.who is None:
                self.who = await self.agent.access.whoami()
            data = {"agent": self.agent, "who": self.who, "store": self.store, "services": self.services,
                    "client": self.client, "role": self.role}
            given = {name: data[name] for name in inspect.signature(handler).parameters
                     if name in ("agent", "who", "store") and name not in kw}

            async def run(_event: Any, _data: dict[str, Any]) -> Any:
                return await handler(*args, **given, **kw)
            return await Bridge()(run, None, data)


def dispatcher_of(role: str, services, *, reattach: bool = True):
    """Диспетчер бота роли `role` над `services` и клиентом агента над его агентом."""
    from awgbot.bot.routers import make_dispatcher
    return make_dispatcher(ROLE_CAPS[role], lazy_client(services, role), services, reattach=reattach)
