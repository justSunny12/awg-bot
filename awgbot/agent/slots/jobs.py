"""jobs.py — такты и долгая задача модуля slots (кроме такта `slots.links` — его объявляет основа, `starts.py`).

| имя | вид, расписание | что делает |
|---|---|---|
| `slots.channel` | долгая задача (весь срок процесса) | слушатель канала: адреса линков, сессии, первое слово |
| `slots.liveness` | `Every(30)`, сдвиг 30 % (своя постоянная: настройку периода зонда маршрутизации нижний модуль не читает) | мёртвые сессии и сессии снятых слотов прочь; `role` при смене; каждые четыре такта — сверка доставки документа, «последний раз на связи», «шлюз молчит» и отбой |
| `slots.terms` | `Every(30)`, сдвиг 30 % (своя постоянная, довод как у живости; шаги сроков шли раз в 30 с, период `monitor` растянул бы их до минут) | сроки смены ключей и довоз её слов; сроки заявок и повтор возврата линка; I1 по плану; молчащий аплинк шлюза при живом линке — заново в ядре |
| `slots.rekey_commit` | по просьбе (`OnDemand`): смена ключей просит его через `COMMIT_DELAY_S` после `link_go` (`Timer.after`) | сторона сервера — на новые ключи (`commit`) у всех смен, где `link_go` ушёл, а переключения ещё не было; сессии на прежних ключах закрываются |
| `slots.deliver` | период `monitor`; будится коммитом и настройками нижних (адреса и аккаунты администратора, резолвер, собственный адрес, имя сервера) и записью настроек, которые едут шлюзам разделом наблюдения (владельцы — `health`, `peers`, `settings`; свой порог температуры — реакцией `CfgPart.reacts`) | пересчёт и полная сверка доставки документов, снятие подстановок адреса сервера, доказанных при прежнем собственном адресе |
| `slots.drift` | период `monitor` | расхождение настроек обвязки: событие раз на расхождение, снятие — при возврате |
| `slots.lanmap` | период `monitor`, первый — на старте; будится коммитом `peers` | таблица адресов в туннеле по образу и таблицы слотов (после перезагрузки хоста — заново) |
| `slots.smb` | период `monitor`, первый — на старте; будится коммитом `devices` | записи резолвера администратора — по службам слотов и тому, что им мешает |

Первые ходы `slots.lanmap` и `slots.smb` — на старте: образы хоста производны от базы, а её могли сменить без
агента (возврат копии) или образ потерять.

Действуют над хостом (`acts = "host"`): `slots.terms`, `slots.lanmap`, `slots.smb`, `slots.rekey_commit`,
`slots.links`. Шаги над хостом (сроки смены ключей и заявок, повтор возврата линка, I1, аплинки шлюзов) — свой такт `slots.terms`, а
не такт живости: тот снимает сессии и шлёт `role`, запрет действий над хостом не должен его глушить.

Сетевых запросов наружу у тактов нет (канал ходит внутри своих линков) — сдвиг ставится только против одновременного
хода тактов. Слот чужой линии такты доставки пропускают сами части (сессии у него нет).
"""
from __future__ import annotations

import logging
import threading
from typing import Callable, Final

from awgbot.agent.kernel.sched import Every, Job, OnDemand, Period, Task
from awgbot.agent.slots._ctx import Ctx
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.slots")

CHANNEL: Final = "slots.channel"
LIVENESS: Final = "slots.liveness"
TERMS: Final = "slots.terms"
REKEY_COMMIT: Final = "slots.rekey_commit"
DELIVER: Final = "slots.deliver"
DRIFT: Final = "slots.drift"
LANMAP: Final = "slots.lanmap"
SMB: Final = "slots.smb"
LIVENESS_EVERY_S: Final = 30
LIVENESS_JITTER_S: Final = 9                 # 30 %
TERMS_EVERY_S: Final = 30
TERMS_JITTER_S: Final = 9                    # 30 %
DELIVER_WAKE: Final = ("identity", "devices", "peers", "resolver", "configs",
                       "health", "settings")


def jobs(ctx: Ctx, liveness: Callable[[], Moment | None]) -> tuple[Job, ...]:
    p = ctx.parts

    def deliver() -> Moment | None:
        return p.cfg.deliver_tick()

    def drift() -> Moment | None:
        p.cfg.drift_tick()
        return None

    def lanmap() -> Moment | None:
        p.lan.tick()
        return None

    def smb() -> Moment | None:
        p.gw.smb_tick()
        return None

    def terms() -> Moment | None:
        for what, fn in (("сроки смены ключей", p.rekey.tick), ("сроки заявок", p.join.tick), ("I1", p.rekey.i1_tick),
                         ("аплинки шлюзов", p.channel.uplinks)):
            try:
                fn()
            except Exception as e:                        # noqa: BLE001 — шаг такта не роняет прочие
                log.warning("slots: такт сроков — %s: %s", what, e)
        return None

    def rekey_commit() -> Moment | None:
        p.rekey.commit_due()
        return None

    return (Job(LIVENESS, Every(LIVENESS_EVERY_S), liveness, jitter=LIVENESS_JITTER_S),
            Job(TERMS, Every(TERMS_EVERY_S), terms, jitter=TERMS_JITTER_S, acts="host"),
            Job(DELIVER, Period("monitor"), deliver, wake=DELIVER_WAKE),
            Job(DRIFT, Period("monitor"), drift),
            Job(LANMAP, Period("monitor"), lanmap, wake=("peers",), acts="host", at_start=True),
            Job(SMB, Period("monitor"), smb, wake=("devices",), acts="host", at_start=True),
            Job(REKEY_COMMIT, OnDemand(), rekey_commit, acts="host"))


def tasks(listen: Callable[[threading.Event], None], wake: Callable[[], None]) -> tuple[Task, ...]:
    """Слушатель канала ждёт своего слова, а не `stop`: остановка будит его побудкой задачи."""
    return (Task(CHANNEL, listen, wake=wake),)


__all__ = ["CHANNEL", "DELIVER", "DELIVER_WAKE", "DRIFT", "LANMAP", "LIVENESS", "LIVENESS_EVERY_S",
           "LIVENESS_JITTER_S", "REKEY_COMMIT", "SMB", "TERMS", "TERMS_EVERY_S", "TERMS_JITTER_S", "jobs",
           "tasks"]
