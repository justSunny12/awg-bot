"""build.py — сборка модуля gw.join: подключение шлюза командой и отметки установки (только шлюз).

    join = gw_join_build.build(base, host=gw_host.api, rekey=rekey.api, channel=gw_channel.api,
                               identity=identity.api, fresh=<база от установщика: () -> bool>)
    …
    rekey_join.put(gw_join_serves.JoinSide(join.api))          # место порта `gw.rekey.JoinSide`
    gw_parts — (…, gw_join_serves.Part(join.api), …)           # порт `gw.channel.Part`, в порядке слоёв

Аргументы (договор сборки сверх общего вида):
- `host` — договор `gw.host`: `quarantine_put(conf, channel_port)` (линк на ключах токена с карантином; отказ `busy`
  и временный отказ службы хоста — наружу как есть, ничего не записано; `failed` — `begin` отказывает `failed{why:
  link, detail}`), `link_conf()` (линк ушёл с ключей токена — открытый ключ живого конфига не тот, что у токена;
  окружение полной обвязки из `AllowedIPs`), `install(channel_port, env)` (`env` — `CLIENT_SUBNET` и, если есть,
  `PEER_LAN_NETS` из конфига линка; `retry`, `busy` и временный отказ — следующий вызов не раньше
  `model.INSTALL_RETRY_S`, такт, разбуженный раньше, ждёт; `failed` — фаза `linked` с причиной `plumbing`), `claim()`
  (токен пометки), `plumbing().mark` (пометка устройства по фактам такта);
- `rekey` — договор `gw.rekey`: `state()` — поля сопряжения в `hello`, пока переход после кода не в `switched` и не
  закреплён; полная обвязка — когда переход этого сопряжения закреплён: фаза `fixed`, `auto = join`, `since` не
  раньше подтверждения кода (запись `fixed` прошлого подключения к новому не относится); `busy()` — строка журнала в
  `begin` (смену прошлого подключения снимает сам `gw.rekey`: её живой конфиг больше не стоит);
- `channel` — договор `gw.channel`: `queue_drop()` (новая команда: ответы прошлому серверу — прочь), `hold(True)` (отказ
  сопряжения `join_refused`: не стучаться до новой команды), `hold(True)` и сразу `hold(False)` в `begin` (подключения
  разрешены, попытка — сразу, сессия прошлого сервера — прочь), `send("join_done" | "installed" | "claim", …)`,
  `state()` (`need` — сервер другой линии: ход `version`; `online`, `joining` — токен пометки при смене пометки);
- `identity` — договор `identity`: `admin_put(привязки описателя + cli:root)` по ящику `join_ok`;
- `fresh` — «база от установщика» (`() -> bool`, читается шагом старта один раз): истинно — шаг старта ставит
  отметку первого запуска, если её нет; не назван — шага нет (первый запуск отмечает только конец сопряжения).
  Источник — у сборки роли: базы агента не было до этого запуска процесса (её создаёт этот старт) либо рядом с
  базой лежит метка свежей установки `.fresh-install`, которую кладёт установщик при установке поверх сохранённых
  данных; метку сборка снимает после шагов старта. Обновлённый агент с прежней базой отметки не получает;
- `hostname` — имя машины для поля `hello.host` (до первой точки, не длиннее 63, только буквы, цифры и «-»).
Из `base`: ядро (ключи `st_gw_join`: `join` — секрет, `first_start`, `installed_sent`), часы (срок токена и окно
«установлен» — секунды эпохи по часам ядра; моменты отметок). Событий нет.

Модуль объявляет ядру:
- такт `gw.join.finish` (`OnDemand`, `wake=("gw.rekey",)`, действует над хостом): фаза `accepted`, переход ключей
  этого сопряжения закреплён (`fixed`), линк не на ключах токена — `install`, фаза `linked`; может вернуть момент
  повтора;
- такт `gw.join.claim` (`OnDemand`, `wake=("gw.host",)`): при живой обычной сессии пометка устройства по фактам такта
  обвязки сменилась на `unmarked | foreign | unconfirmed` — токен пометки снова;
- шаг старта `gw.join.resume` (тот же шаг, что такт `finish`: перезапуск между фиксацией ключей и обвязкой) и — если
  назван `fresh` — шаг `gw.join.first_start`.
Порты `gw.channel.Part` и `gw.rekey.JoinSide` исполняют `serves.Part`, `serves.JoinSide` — строятся только над `Api`
этой сборки.

Порядок сессии сопряжения со стороны шлюза: `begin` (линк по токену, запись `pairing`) → `hello{join, eph, host}` →
`join_eph` (код — в ход терминала, ключ ящика — в память) → [`join_wrong{left}`]* → `join_ok` (администратор, фаза
`accepted`) → `link_next{box}` / `link_go` (`gw.rekey`, ящик открывает `JoinSide`) → сессия на прежних ключах закрыта →
обычная сессия на новых ключах: фиксация в `gw.rekey` (запись `fixed`) → такт `gw.join.finish` → `install` →
`linked` → первый документ (`gw.cfg` зовёт `doc_applied`): отметка первого запуска, если её нет, «установлен» считается
сказанным, `done`, `join_done` → `join_done_ok` (`join_done` больше не шлётся, ход `done` виден терминалу до
следующей команды). Отказ сервера `join_refused` на любом шаге до кода —
фаза `refused`, подключения остановлены.
"""
from __future__ import annotations

import socket
from typing import Callable, Final

from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.host import api as gwhost_api
from awgbot.agent.gw.join import finish
from awgbot.agent.gw.join.api import Api
from awgbot.agent.gw.join.ctx import Ctx
from awgbot.agent.gw.join.ops import GwJoin
from awgbot.agent.gw.join.store import MODULE, Store
from awgbot.agent.gw.rekey import api as rekey_api
from awgbot.agent.identity import api as identity_api
from awgbot.agent.kernel.sched import Job, OnDemand
from awgbot.agent.kernel.wiring import Base, Built, Start
from awgbot.proto.types import Moment

NAME: Final = MODULE
FINISH_JOB: Final = "gw.join.finish"
CLAIM_JOB: Final = "gw.join.claim"
RESUME: Final = "gw.join.resume"
FIRST_START: Final = "gw.join.first_start"


def build(base: Base, *, host: gwhost_api.Api, rekey: rekey_api.Api, channel: channel_api.Api,
          identity: identity_api.Api, fresh: Callable[[], bool] | None = None,
          hostname: Callable[[], str] = socket.gethostname) -> Built[Api]:
    ctx = Ctx(store=Store(base.kernel, clock=base.clock, strict=base.strict), host=host, rekey=rekey,
              channel=channel, identity=identity, clock=base.clock, hostname=hostname)

    def run_finish() -> Moment | None:
        return finish.finish(ctx)

    def run_claim() -> Moment | None:
        return finish.mark_changed(ctx)

    def resume() -> None:
        finish.finish(ctx)

    starts = [Start(RESUME, resume)]
    if fresh is not None:
        is_fresh = fresh

        def first() -> None:
            if is_fresh():
                finish.note_first_start(ctx)

        starts.insert(0, Start(FIRST_START, first))
    jobs = (Job(FINISH_JOB, OnDemand(), run_finish, wake=("gw.rekey",), acts="host"),
            Job(CLAIM_JOB, OnDemand(), run_claim, wake=("gw.host",)))
    return Built[Api](NAME, Api, GwJoin(ctx), jobs=jobs, starts=tuple(starts))


__all__ = ["CLAIM_JOB", "FINISH_JOB", "FIRST_START", "NAME", "RESUME", "build"]
