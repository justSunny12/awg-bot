"""build.py — сборка модуля gw.join: подключение шлюза командой и отметки установки (только шлюз).

    join_past: Bind[tuple[gw_join_needs.Past, ...]] = Bind("gw.join.past")
    join = gw_join_build.build(base, host=gw_host.api, rekey=rekey.api, channel=gw_channel.api,
                               identity=identity.api, past=join_past, fresh=<база от установщика: () -> bool>)
    …
    join_past.put((gw_cfg_serves.Past(cfg.api), gw_keep_serves.Past(keep.api)))   # держатели присланного прежним сервером
    rekey_join.put(gw_join_serves.JoinSide(join.api))          # место порта `gw.rekey.JoinSide`
    gw_parts — (…, gw_join_serves.Part(join.api), …)           # порт `gw.channel.Part`, в порядке слоёв

Аргументы (договор сборки сверх общего вида):
- `host` — договор `gw.host`: `quarantine_put(conf, channel_port)` (линк на ключах токена с карантином; отказ `busy`
  и временный отказ службы хоста — наружу как есть, ничего не записано; `failed` — `begin` отказывает `failed{why:
  link, detail}`), `link_conf()` (линк ушёл с ключей токена — открытый ключ живого конфига не тот, что у токена;
  окружение полной обвязки из `AllowedIPs`), `install(channel_port, env)` (`env` — `CLIENT_SUBNET` и, если есть,
  `PEER_LAN_NETS` из конфига линка; `ok` — фаза `linked`; `retry`, `busy`, временный отказ и `failed` — фаза
  остаётся `keyed`, следующий вызов не раньше `model.INSTALL_RETRY_S`, такт, разбуженный раньше, ждёт; `failed` —
  причина `plumbing` в ходе, из памяти процесса), `probe().link.handshake` (повтор той же команды при фазе
  `pairing`: `absent` — интерфейса линка нет, линк по токену ставится заново);
- `rekey` — договор `gw.rekey`: `state()` — поля сопряжения в `hello` фазы `accepted`, пока переход после кода не в
  `switched`; `busy()` — строка журнала в `begin` (смену прошлого подключения снимает сам `gw.rekey`: её живой
  конфиг больше не стоит). Закрепление перехода модуль узнаёт не чтением, а портом `JoinSide.fixed()`;
- `channel` — договор `gw.channel`: `queue_drop()` (новая команда: ответы прошлому серверу — прочь), `hold(True)` (отказ
  сопряжения `join_refused` и шаг старта при записанной фазе `refused`: не стучаться до новой команды), `hold(False)` и
  `reconnect()` в `begin` (подключения разрешены, сессия прошлого сервера — прочь, попытка — сразу), `reconnect()` на
  `join_done_ok` в сессии, где кончилось сопряжение, `send("join_done" | "installed", …)`,
  `state()` (`need` — сервер другой линии: ход `version`);
- `identity` — договор `identity`: `admin_put(привязки описателя + cli:root)` по ящику `join_ok`;
- `past` — место порта `needs.Past` (перечень держателей присланного прежним сервером; исполняют
  `gw/cfg/serves.py::Past`, `gw/keep/serves.py::Past`): новая команда, чей линк встал, зовёт `forget()` каждого в транзакции записи сопряжения
  — после записи и `queue_drop`; повтор той же команды и команда, чей линк не поднялся, — не зовут;
- `fresh` — «база от установщика» (`() -> bool`, читается шагом старта один раз): истинно — шаг старта ставит
  отметку первого запуска, если её нет; не назван — шага нет (первый запуск отмечает только конец сопряжения).
  Источник — у сборки роли: базы агента не было до этого запуска процесса (её создаёт этот старт) либо рядом с
  базой лежит метка свежей установки `.fresh-install`, которую установщик кладёт на каждом первом прогоне шлюза
  (так узнаётся и база прерванной установки — отметки ещё нет); метку сборка снимает после шагов старта. Отметку,
  которая уже есть, метка не двигает, и у установки поверх оставленных данных `gw.keep` прежний: это не новая
  установка. Обновлённый агент с прежней базой отметки не получает;
- `hostname` — имя машины для поля `hello.host` (до первой точки, не длиннее 63, только буквы, цифры и «-»).
Из `base`: ядро (ключи `st_gw_join`: `join` — секрет, `first_start`, `installed_sent`), часы (срок токена и окно
«установлен» — секунды эпохи по часам ядра; моменты отметок), таймер (шаг старта в фазе `keyed` будит такт
`gw.join.finish`). Событий нет.

Модуль объявляет ядру:
- такт `gw.join.finish` (`OnDemand`, `wake=("gw.rekey",)` — фазу `keyed` пишет транзакция фиксации `gw.rekey`,
  действует над хостом, ходит в сеть — сдвиг `model.INSTALL_JITTER_S` ставит ядро и первой обвязке, и повтору):
  фаза `keyed` — `install`, пока не встанет, затем фаза `linked`; может вернуть момент повтора;
- шаг старта `gw.join.resume`: записана фаза `refused` — `channel.hold(True)` до первой попытки канала (остановка
  подключений — память процесса канала, после перезапуска агента её восстанавливает этот шаг; снимает новая команда
  подключения); фаза `keyed` — `Timer.wake` такта `finish` (перезапуск между фиксацией ключей и обвязкой; сам шаг
  обвязку не ставит); и — если назван `fresh` — шаг `gw.join.first_start`.
Порты `gw.channel.Part` и `gw.rekey.JoinSide` исполняют `serves.Part`, `serves.JoinSide` — строятся только над `Api`
этой сборки.

Порядок сессии сопряжения со стороны шлюза: `begin` (линк по токену, запись `pairing`) → `hello{join, eph, host}` →
`join_eph` (код — в ход терминала, ключ ящика — в память) → [`join_wrong{left}`]* → `join_ok` (администратор, фаза
`accepted`) → `link_next{box}` / `link_go` (`gw.rekey`, ящик открывает `JoinSide`) → сессия на прежних ключах закрыта →
обычная сессия на новых ключах: фиксация в `gw.rekey` (`JoinSide.fixed()`, фаза `keyed`) → такт `gw.join.finish` →
`install` (повтор до удачи) →
`linked` → первый документ (`gw.cfg` зовёт `doc_applied`): отметка первого запуска, если её нет, «установлен» считается
сказанным, `done`, `join_done` → `join_done_ok` (`join_done` больше не шлётся, ход `done` виден терминалу до
следующей команды). Отказ сервера `join_refused` на любом шаге до кода —
фаза `refused`, подключения остановлены (и после перезапуска агента — шагом старта `gw.join.resume`).

Сопряжение кончилось в той же сессии, где пришёл первый документ (`doc_applied` → `join_done` → `join_done_ok`):
приветствие этой сессии шло без полей копии настроек (фаза сопряжения), и обмен копией начинается только с новой
сессии — на `join_done_ok` модуль зовёт `channel.reconnect()` (после записи `acked`; ответ документа серверу к этому
моменту уже ушёл — слова сессии идут по порядку). Конец сопряжения подтверждён в более поздней сессии (её привет уже с
полями копии) — переподключения нет; отметка «кончилось в этой сессии» — память процесса, её снимает начало
следующей обычной сессии.

Повтор той же команды при фазе `pairing`, когда интерфейса линка на хосте нет (`gw.host.probe().link.handshake ==
"absent"`: после перезагрузки хоста линк по токену сам не встаёт), ставит линк по токену заново
(`quarantine_put`) и зовёт `channel.reconnect()`; запись сопряжения и эфемерная пара те же. Линк есть или его
состояние не узнать — повтор линк не трогает.
"""
from __future__ import annotations

import socket
from typing import Callable, Final

from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.host import api as gwhost_api
from awgbot.agent.gw.join import finish
from awgbot.agent.gw.join.api import Api
from awgbot.agent.gw.join.ctx import Ctx
from awgbot.agent.gw.join.model import INSTALL_JITTER_S
from awgbot.agent.gw.join.needs import Past
from awgbot.agent.gw.join.ops import GwJoin
from awgbot.agent.gw.join.store import MODULE, Store
from awgbot.agent.gw.rekey import api as rekey_api
from awgbot.agent.identity import api as identity_api
from awgbot.agent.kernel.sched import Job, OnDemand
from awgbot.agent.kernel.wiring import Base, Bind, Built, Start
from awgbot.proto.types import Moment

NAME: Final = MODULE
FINISH_JOB: Final = "gw.join.finish"
RESUME: Final = "gw.join.resume"
FIRST_START: Final = "gw.join.first_start"


def build(base: Base, *, host: gwhost_api.Api, rekey: rekey_api.Api, channel: channel_api.Api,
          identity: identity_api.Api, past: Bind[tuple[Past, ...]], fresh: Callable[[], bool] | None = None,
          hostname: Callable[[], str] = socket.gethostname) -> Built[Api]:
    ctx = Ctx(store=Store(base.kernel, clock=base.clock, strict=base.strict), host=host, rekey=rekey,
              channel=channel, identity=identity, clock=base.clock, hostname=hostname, past=past)

    def run_finish() -> Moment | None:
        return finish.finish(ctx)

    def resume() -> None:
        finish.resume(ctx, lambda: base.timer.wake(FINISH_JOB))

    starts = [Start(RESUME, resume)]
    if fresh is not None:
        is_fresh = fresh

        def first() -> None:
            if is_fresh():
                finish.note_first_start(ctx)

        starts.insert(0, Start(FIRST_START, first, fresh=True))
    jobs = (Job(FINISH_JOB, OnDemand(), run_finish, wake=("gw.rekey",), acts="host", network=True,
                jitter=INSTALL_JITTER_S),)
    return Built[Api](NAME, Api, GwJoin(ctx), jobs=jobs, starts=tuple(starts))


__all__ = ["FINISH_JOB", "FIRST_START", "NAME", "RESUME", "build"]
