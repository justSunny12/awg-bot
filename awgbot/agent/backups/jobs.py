"""jobs.py — такты модуля backups.

- `backups.monthly` — месячная копия в назначенный день и час (`late="run"`: исполнить, когда бы ни дошла
  очередь), сдвиг до получаса; расписание пересчитывается правкой дня и часа. Первый запуск (месяц копий
  ещё не записан: свежая установка) только запоминает месяц — копия начнётся со следующего. Фраза не
  задана — событие пропуска (раз на месяц); копия ждёт подключения или смены ключей — повтор через
  300 с ± 40 %, без события; собрана, но не доставлена — повтора нет: копия ждёт доставки событием, и такт
  её месяц заново не снимает;
- `backups.catchup` — один раз после старта: догон месячной, только когда назначенный момент месяца прошёл
  (первый запуск и здесь только запоминает месяц);
- `backups.event` — раз в 5 минут и по коммиту слотов, адресов и настроек сети (`slots`, `peers`,
  `configs`): сверка отпечатков с последней полной копией, отметка «нужна копия», созревшая отметка
  (10 минут тишины, нет подключения и смены ключей) — копия;
- `backups.restore_wait` — раз в минуту и по коммиту слотов (в том числе вида «счётчики»): после
  восстановления — кто из шлюзов вышел на связь, кто не вышел за срок;
- `backups.sweep` — раз в 10 минут: отложенная копия старше часа и подготовленное без запуска — прочь;
  запуск восстановления, чей вызов вернулся, сверяется с занятостью установщика; маркер отказа
  восстановления — событием: отказ «хост занят» сценарий агенту перезапуском не сообщает.

Месячная копия, догон и копия по отметке действуют над хостом (`acts="host"`): пока действия над хостом
запрещены или решения пишет другой процесс — пропуск. Они же ходят в сеть (письмо с копией) — `network=True`:
сдвиг и у такта, разбуженного коммитом.
"""
from __future__ import annotations

from typing import Callable, Final

from awgbot.agent.backups.model import DAY, HOUR
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.sched import Every, Job, Monthly, OnStart, When
from awgbot.proto.types import Moment

MONTHLY: Final = "backups.monthly"
CATCHUP: Final = "backups.catchup"
EVENT: Final = "backups.event"
WAIT: Final = "backups.restore_wait"
SWEEP: Final = "backups.sweep"
PROVISION: Final = "backups.restore_provision"
MONTHLY_JITTER_S: Final = 1800
CATCHUP_JITTER_S: Final = 60
EVENT_EVERY_S: Final = 300
EVENT_JITTER_S: Final = 120
WAIT_EVERY_S: Final = 60
WAIT_JITTER_S: Final = 15
SWEEP_EVERY_S: Final = 600
SWEEP_JITTER_S: Final = 60
SERVER: Final = frozenset({"server"})


def _run(fn: Callable[[], None]) -> Callable[[], Moment | None]:
    def run() -> Moment | None:
        fn()
        return None
    return run


def jobs(conf: Conf, *, monthly: Callable[[], None], catchup: Callable[[], None], event: Callable[[], None],
         wait: Callable[[], None], sweep: Callable[[], None],
         provision: Callable[[], None] = lambda: None) -> tuple[Job, ...]:
    def month_when() -> When:
        return Monthly(int(conf.get(DAY)), int(conf.get(HOUR)))

    return (Job(MONTHLY, month_when, _run(monthly), jitter=MONTHLY_JITTER_S, late="run", rethink=(DAY, HOUR),
                network=True, acts="host", roles=SERVER),
            Job(CATCHUP, OnStart(), _run(catchup), jitter=CATCHUP_JITTER_S, late="run", network=True,
                acts="host", roles=SERVER),
            Job(EVENT, Every(EVENT_EVERY_S), _run(event), jitter=EVENT_JITTER_S, wake=("slots", "peers", "configs"),
                network=True, acts="host", roles=SERVER),
            Job(WAIT, Every(WAIT_EVERY_S), _run(wait), jitter=WAIT_JITTER_S, wake=("slots",), wake_counters=True,
                roles=SERVER),
            Job(SWEEP, Every(SWEEP_EVERY_S), _run(sweep), jitter=SWEEP_JITTER_S, roles=SERVER),
            # после шагов старта: шаг итога восстановления просит развернуть обвязку, а развёртывание идёт
            # минутами — старт агента его не ждёт
            Job(PROVISION, OnStart(), _run(provision), late="run", acts="host", roles=SERVER))


__all__ = ["CATCHUP", "EVENT", "MONTHLY", "PROVISION", "SWEEP", "WAIT", "jobs"]
