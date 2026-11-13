"""who.py — кто пишет боту: ответ агента «кто я» и вид своего профиля.

Роль человека в чате решает агент: `access.whoami` называет участника актора
события, его роли, свой профиль и профиль-держатель. Свой профиль бот читает
одной пачкой — профиль, подписка, трафик месяца — и отдаёт текстам видом с
прежними именами полей (`bot/screens/profile.py`).

Вид собирается у своего профиля, а у держателя (у кого лишь переданные
устройства) — у его профиля-держателя: его агент держателю читать даёт.
Отказ одного из чтений пачки — вида нет, отказ не скрывается: строка в журнал.

Ответ бот помнит (`cache`): без памяти охрана входа ходила бы к агенту на КАЖДОЕ
событие (у пользователя — «кто я» и пачка чтений своего профиля, у постороннего —
«кто я»). Память с коротким сроком закрывает это; что ответ устарел, боту говорит агент —
точкой «состав доступа изменился», на которую память подписывает сборка диспетчера
(`follow`). Любая запись в базу агента сбрасывает память целиком: людей единицы, и
«сбросить всё» дешевле, чем помнить, кто от чего зависит.
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Final, Protocol

from awgbot.agent.access.model import Who
from awgbot.bot.screens.profile import ProfileView, view
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.bot")


@dataclass(frozen=True)
class Seen:
    """Что бот узнал о человеке на входе: ответ «кто я» и вид своего профиля (`None` — нет)."""
    who: Who
    profile: ProfileView | None = None


TTL_SECONDS: Final = 15.0
_ACCOUNT: Final = re.compile(r"telegram:([0-9]{1,20})")   # актор — аккаунт Telegram: только ASCII-цифры


class Cache:
    """Память «кто это»: аккаунт Telegram → (роль, профиль прежнего вида, что бот узнал на входе).
    Ключи меньше нуля — не аккаунты: производные охраны входа с тем же сроком и сбросом
    (аккаунты администратора второго сервера, признак «он же администратор этого»).

    Читает и пишет её цикл бота, сбрасывает — подписчик точки агента из чужого потока (коммит
    базы — в рабочем потоке, тела резерва — в потоке канала пары): каждая правка — одно
    действие над словарём, замка и ожиданий нет. Запись, положенная в миг сброса, проживёт
    не дольше срока — как и прежде."""

    def __init__(self) -> None:
        self._records: dict[int, tuple[float, str, object, object]] = {}

    def get(self, uid: int) -> tuple[str, object, object] | None:
        hit = self._records.get(uid)
        if hit is None or hit[0] < time.monotonic():
            return None
        return hit[1], hit[2], hit[3]

    def put(self, uid: int, role: str, client: object, seen: object = None) -> None:
        self._records[uid] = (time.monotonic() + TTL_SECONDS, role, client, seen)

    def drop(self, uid: int) -> None:
        """Забыть одну запись: роль аккаунта сменилась его же действием (предъявил код) — следующее
        его событие не должно ждать срока записи, даже если сброс по записи в базу до бота не дошёл."""
        self._records.pop(int(uid), None)

    def changed(self, actor: str | None = None) -> None:
        """Подписчик точки агента «состав доступа изменился». Актор не назван — забыть всё;
        назван аккаунт Telegram — забыть его запись; иной актор (терминал, ключ API) аккаунтом
        здесь не числится, а что от него зависит, память не знает — забыть всё."""
        account = _ACCOUNT.fullmatch(actor) if actor is not None else None
        if account is not None:
            self.drop(int(account.group(1)))
            return
        self._records.clear()


# Память процесса бота: одна на процесс, как и охрана входа его диспетчера. Обработчик, после
# действия которого роль аккаунта сменилась, и фильтр экрана роли берут её отсюда же.
cache: Final = Cache()


class Changes(Protocol):
    """Откуда бот узнаёт, что ответ «кто я» устарел (точка агента в процессе; с разделением
    процессов — подписка на служебное событие провода)."""

    def subscribe(self, fn: Callable[[Any], None]) -> None: ...


def follow(changes: Changes) -> None:
    """Подписать память «кто это» на смену состава доступа у агента — единственная привязка,
    которую делает сборка диспетчера; повторная — та же подписка."""
    changes.subscribe(cache.changed)


async def whoami(agent: Any) -> Who:
    """Ответ агента «кто я» для актора текущей области событий."""
    got: Who = await agent.access.whoami()
    return got


async def own_profile(agent: Any, who: Who) -> ProfileView | None:
    """Вид своего профиля актора (у держателя — профиля-держателя) одной пачкой чтений; профиля
    нет (или сборка без профилей, как у шлюза) — `None`."""
    pid = who.profile if who.profile is not None else who.holder
    if pid is None or "users" not in agent.modules:
        return None
    got = await agent.batch(agent.users.get.call(pid), agent.subscription.get.call(pid),
                            agent.traffic.month.call(pid), partial=True)
    refused = [x for x in got if isinstance(x, ApiError)]
    if refused:
        log.warning("доступ: вид профиля %s не собран — %s", pid,
                    ", ".join(f"{e.name} {dict(e.data)}" for e in refused))
        return None
    profile, sub, usage = got
    return view(profile, sub, usage)


__all__ = ["Cache", "Seen", "TTL_SECONDS", "cache", "follow", "own_profile", "whoami"]
