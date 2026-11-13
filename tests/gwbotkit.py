"""Бот шлюза над настоящим агентом шлюза — для тестов, которые зовут его обработчики напрямую или
снимают его экраны.

Обработчики бота шлюза ходят к агенту шлюза (договор `gw`), а части агента, которые сами ходят на
хост (SSH-доступ, свои списки, рецепт роутера, «несёт ли трафик», восстановление обвязки), в тестах подменены двойником
хоста на сервисах шлюза: методами прежнего слоя тех же имён (`ssh_screen`, `lan_domains`, …).
`route(services, mp)` переводит такие части агента на методы двойника — только те, что двойник
переопределил (прочие остаются телом модуля: метод прежнего слоя сам зовёт часть агента, и
переход на него замкнулся бы в кольцо). Отказ двойника — кодом договора (`ApiError`), как у модуля.

`thin(services)` — обработчик, переведённый на клиента агента, позванный напрямую от администратора
шлюза (`tests/botagent.Thin`); администратор заводится в идентичность шлюза, как после старта службы.
"""
from __future__ import annotations

from typing import Any

from awgbot.common import config

ROUTES: dict[str, tuple[tuple[str, str], ...]] = {
    "ssh": (("screen", "ssh_screen"), ("allow_current", "ssh_allow_current"), ("allow_add", "ssh_allow_add"),
            ("allow_remove", "ssh_allow_remove"), ("filter_on", "ssh_filter_on"), ("filter_off", "ssh_filter_off"),
            ("port_busy", "ssh_port_busy"), ("port_change", "ssh_port_change")),
    "lan": (("lan_own_lists", "lan_own_lists"), ("lan_domains", "lan_domains"),
            ("lan_router_params", "lan_router_params")),
    "own": (("own_status", "own_status"), ("own_active", "own_active")),
    "report": (("carries_traffic", "carries_traffic"),),
    "host": (("reassert", "reassert"),),
}


def _overridden(services: Any, name: str) -> bool:
    """Двойник переопределил метод прежнего слоя: на экземпляре или в своём классе."""
    from awgbot.domain.gateway import GatewayServices
    if name in vars(services):
        return True
    mine = getattr(type(services), name, None)
    return mine is not None and mine is not getattr(GatewayServices, name, None)


def route(services: Any, mp: Any = None) -> None:
    """Части агента шлюза, которые ходят на хост, — к методам двойника хоста (см. шапку); `mp` —
    подмена с откатом (снимки), без него — до конца жизни объекта сервисов (тест)."""
    agent = services.agent
    for part, pairs in ROUTES.items():
        target = getattr(agent, part)
        if target is None:
            continue
        for name, method in pairs:
            if not _overridden(services, method):
                continue
            if mp is not None:
                mp.setattr(target, name, getattr(services, method))
            else:
                setattr(target, name, getattr(services, method))


def thin(services: Any, uid: int | None = None, *, routed: bool = True) -> Any:
    """Позвать обработчик бота шлюза напрямую от администратора `uid` (по умолчанию — из окружения)."""
    from tests.botagent import Thin
    uid = int(config.ADMIN_ID if uid is None else uid)
    cache = services.__dict__.setdefault("_gwbotkit_thin", {})
    if uid not in cache:
        services.db.admin_sync(uid)
        cache[uid] = Thin(services, uid, role="admin")
    if routed:
        route(services)                     # и подмены методов двойника, сделанные тестом после первого вызова
    return cache[uid]


def relay_here(mp: Any) -> None:
    """Порт отправки серверу (`runtime/gwrelay`) — в цикл этого теста, как в процессе шлюза: ответ на
    вопрос, сверка своих списков, снимок после восстановления уходят клиентом канала (`linkclient`)
    этого цикла. Отправку, которую порт ставит в цикл без ожидания, тест дожидается тут же — вызов
    агента идёт в нити и ждёт её конца (событие, а не срок): проверка после обработчика видит, что
    ушло. Зовётся из теста или асинхронной фикстуры (нужен идущий цикл)."""
    import asyncio

    from awgbot.runtime import gwrelay
    loop = asyncio.get_running_loop()
    real = gwrelay._soon

    def soon(what: str, make: Any) -> Any:
        fut = real(what, make)
        if fut is not None and not gwrelay._in(loop):
            fut.result(timeout=10)
        return fut
    mp.setattr(gwrelay, "_loop", loop)
    mp.setattr(gwrelay, "_soon", soon)


def reported(services: Any, mp: Any) -> list[dict[str, Any]]:
    """Ответы человека о разделах документа, ушедшие серверу: ответ модуля документа, за которым тело
    `gw.answer` поставило ответ серверу в очередь и позвало отправку сразу (порт `Relay.cfg_ack`)."""
    got: list[dict[str, Any]] = []
    last: dict[str, Any] = {}
    cfg = services.agent.cfg
    real = cfg.answer

    def answer(section: str, accept: bool) -> Any:
        last["answer"] = real(section, accept)
        return last["answer"]
    mp.setattr(cfg, "answer", answer)
    mp.setattr(services.agent.gw._relay, "cfg_ack", lambda: got.append(last["answer"]))
    return got


def mark(services: Any, name: str) -> list[int] | None:
    """[чат, сообщение] отметки интерфейса в хранилище бота (`q:link`, `q:keep`, `restart_wait`) — без
    снятия: проверка теста не должна съесть отметку, которой потом править сообщение."""
    from awgbot.bot import store
    with store.of(services).files.read() as c:
        row = c.execute("SELECT chat, message FROM ui_mark WHERE name = ?", (name,)).fetchone()
    return None if row is None else [int(row[0]), int(row[1])]


__all__ = ["ROUTES", "mark", "relay_here", "reported", "route", "thin"]
