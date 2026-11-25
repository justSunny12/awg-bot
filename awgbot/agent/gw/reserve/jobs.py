"""jobs.py — такты и долгие задачи gw.reserve (договор — докстрока `api.py`).

- `gw.reserve.tick` (`Every(TICK_S)`, сдвиг до `TICK_JITTER_S`, ходит в сеть): подсказка адреса сервера (до проверки
  раздела: раздел могли снять посреди пробы, а её итог должен наступить) → линк к резерву со слов хоста → живость
  резерва → решение о пересылке → повтор подъёма линка → обход Telegram и перерезолв аплинка. Шаг, упавший с
  исключением, следующие не отменяет (строка журнала);
- `gw.reserve.quorum` (`Every(TICK_S)`, сдвиг до `QUORUM_JITTER_S`) — отдельно: медленные шаги такта резерва задержали
  бы голосующего; зонды и сокеты по разделу, создание и снятие голосующих, взгляд первым словом новой сессии
  гостевого канала; для сроков голосующих — запасной путь;
- `gw.reserve.guest` — клиент гостевого канала; `gw.reserve.probes` — ответы на пробы зондов и сроки голосующих
  (пробы, досылки, смена взгляда, конец обязательства): оборот ждёт ответа не дольше ближайшего срока.
"""
from __future__ import annotations

from typing import Callable, Final

from awgbot.agent.gw.reserve._ctx import Ctx, Parts, log
from awgbot.agent.gw.reserve.model import TICK_S
from awgbot.agent.kernel.sched import Every, Job, Task
from awgbot.proto.types import Moment

TICK: Final = "gw.reserve.tick"
QUORUM: Final = "gw.reserve.quorum"
GUEST: Final = "gw.reserve.guest"
PROBES: Final = "gw.reserve.probes"
TICK_JITTER_S: Final = 1
QUORUM_JITTER_S: Final = 1


def _step(name: str, fn: Callable[[], None]) -> None:
    try:
        fn()
    except Exception as e:                                # noqa: BLE001 — шаг такта соседние шаги не отменяет
        log.info("reserve: %s: %s", name, e)


def tick(ctx: Ctx, parts: Parts) -> Moment | None:
    now = ctx.mono()
    _step("подсказка адреса", parts.srvaddr.tick)
    if ctx.store.section() is None:
        parts.tgvia.forget()
        return None
    _step("линк к резерву", parts.watch.refresh)
    _step("живость резерва", lambda: parts.watch.tick(now))
    _step("решение о пересылке", parts.forward.decide)
    _step("повтор подъёма линка", lambda: parts.section.retry_tick(now))
    _step("обход Telegram", lambda: parts.tgvia.tick(now))
    return None


def quorum(parts: Parts) -> Moment | None:
    try:
        parts.voters.tick()
    except Exception as e:                                # noqa: BLE001 — такт голосующего не роняет планировщик
        log.warning("кворум (шлюз): такт: %s", e)
    return None


def declare(ctx: Ctx, parts: Parts) -> tuple[tuple[Job, ...], tuple[Task, ...]]:
    jobs = (Job(TICK, Every(TICK_S), lambda: tick(ctx, parts), network=True, jitter=TICK_JITTER_S),
            Job(QUORUM, Every(TICK_S), lambda: quorum(parts), jitter=QUORUM_JITTER_S))
    tasks = (Task(GUEST, parts.guest.run), Task(PROBES, parts.voters.run))
    return jobs, tasks


__all__ = ["GUEST", "PROBES", "QUORUM", "QUORUM_JITTER_S", "TICK", "TICK_JITTER_S", "declare", "quorum", "tick"]
