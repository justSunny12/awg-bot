"""Мир сервера для стенда экранов — только операциями договоров агента, никогда записью в базу.

Открытые на проводе операции идут по проводу — тем же соединением, что у бота, от того, кто вправе их звать
(администратор, владелец, незнакомец с кодом), каждое действие под своим ключом. `@internal` — исполнителем модуля
в процессе, как их зовут такты и соседи. Состояние, которого ни один законный актор не мог бы создать, так не
собрать — стенд это ловит отказом агента. Время мира идёт только вперёд: прошлое (момент заведения, истёкший срок)
строится шагами по времени от `T0` часов стенда, а не отмоткой; шаг назад — `ValueError` часов.

Устройства и опрос трафика добавит первый сценарий, которому они нужны, вместе с ответами модели хоста (ключи,
пиры интерфейса, счётчики учёта): без них такие шаги — `Unprogrammed`.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from awgbot.agent.health import api as health_api
from awgbot.agent.health.model import Resources
from awgbot.agent.identity import api as identity_api
from awgbot.agent.identity.model import BindingRef, Claimed, Issued
from awgbot.agent.people import api as people_api
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import Profile
from awgbot.bot.agent import Link, acting, written
from tests5.bot._chat import BOT_ID
from tests5.kit import FakeClock

from .agent import Agent

ADMIN = 7                             # Telegram администратора стенда (`config.ADMIN_ID` эталонов 4.2.0)
PERSON = 1001                         # Telegram человека снимка по умолчанию


@dataclass
class World:
    agent: Agent
    link: Link
    clock: FakeClock
    admin: int = ADMIN
    access_due: bool = False                # доступ через шлюзы развёрнут, включить — с первым шлюзом (`world_admin.routing`)
    _n: int = 0

    async def wire(self, uid: int, api: type, module: str, op: str, *args: Any, to: int | None = None,
                   **kw: Any) -> Any:
        """Операция по проводу от `telegram:<uid>` под своим ключом действия."""
        self._n += 1
        with acting(f"telegram:{uid}", written(BOT_ID, 0, self._n)):
            return await getattr(self.link.of(api, module, to=to), op)(*args, **kw)

    def inner(self, module: str) -> Any:
        """Исполнитель модуля в процессе — для `@internal`."""
        return self.agent.api(module)


async def admin(w: World, uid: int = ADMIN) -> None:
    """Администратор с аккаунтом Telegram `uid` (4.2.0: `config.ADMIN_ID` в `shots_admin_common.py`): участник
    с ролью `admin` и привязкой, его профиль администратора."""
    w.admin = uid
    ref = BindingRef(provider="telegram", subject=str(uid), label="Admin", handle="")
    w.inner("identity").admin_put([ref])
    w.inner("users").admin_ensure()


@dataclass(frozen=True)
class Made:
    """Новый профиль и код его приглашения."""
    profile: Profile
    invite: Issued


async def profile(w: World, name: str, limit: int = 3, kind: str | None = None) -> Made:
    """Профиль, ждущий приглашения, от администратора (4.2.0: `db.add_client` в `shots_client.py`) и код
    приглашения — как их получает бот: заведение, затем выпуск кода."""
    got: Profile = await w.wire(w.admin, people_api.Api, "people", "create", name, limit, kind)
    issued: Issued = await w.wire(w.admin, users_api.Api, "users", "invite", got.id)
    return Made(got, issued)


async def claim(w: World, uid: int, code: str, label: str = "P") -> Claimed:
    """Человек `uid` предъявляет код (4.2.0: `activate_client` в `shots_client.py`)."""
    got: Claimed = await w.wire(uid, identity_api.Api, "identity", "claim", code, label, "", f"telegram:{BOT_ID}")
    return got


async def seen(w: World, uid: int, label: str = "", bot: int | str = BOT_ID) -> bool:
    """Человек `uid` писал боту `bot` (номер; умолчание — бот стенда) — отметка «диалог открыт» с этим ботом, без
    которой цикл событий ему не доставляет (4.2.0 слал всем привязанным). Своей привязке — от самого человека, как
    отмечает вход."""
    got: bool = await w.wire(uid, identity_api.Api, "identity", "seen", "telegram", str(uid), label, "",
                             f"telegram:{bot}")
    return got


async def dates(w: World, profile_id: int, start: datetime, end: datetime | None) -> Any:
    """Даты периода как есть, от администратора (4.2.0: `update_client_fields(sub_start, sub_end)`)."""
    return await w.wire(w.admin, subscription_api.Api, "subscription", "dates_put", profile_id, w.clock.clock.moment(start),
                        None if end is None else w.clock.clock.moment(end), False)


def at(w: World, moment: datetime) -> None:
    """Часы мира вперёд (4.2.0: `timeutil.now` подменой); назад — `ValueError`."""
    w.clock.set(moment)


async def measure(w: World) -> Resources:
    """Замер хоста от администратора (4.2.0: `set_state("service_started_at")`, подмена `psutil`)."""
    got: Resources = await w.wire(w.admin, health_api.Api, "health", "measure")
    return got


__all__ = ["ADMIN", "PERSON", "Made", "World", "admin", "at", "claim", "dates", "measure", "profile", "seen"]
