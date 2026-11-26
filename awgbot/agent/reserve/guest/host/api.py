"""api.py — внутренний договор строки `guest` бота резерва (`guest/host`): `GuestHost`.

Бот резерва — хозяин гостевого экземпляра на своём сервере: принимает его слова по локальному каналу (подпакет
исполняет сторону `guest.ctl.api.HostSide` для слушателя канала — класс клиента `guest`) и раздаёт их: `tg_taken`,
`replica`, `released` — автомату `in` (`guest:tg_taken`, `guest:replica`, `guest:released_jrn`); слова журнала —
подпакету журнала; `qcount` — кворуму; `jro`, `webhook` и ответ на «вернуть запись» — своей строке `guest`;
`online` — память (устройств основы на связи у гостя); `back_req` — автомату `in` (просьба основе вернуть
пользователей); `blocks` — журналу (держатель — серверу, где остались сессии); `hello` — повтор недоставленного
(`tg{go}`, `state`, `takeover`, `released`, `tg_retake`) соседями по их фактам и кворуму (`Quorum.guest_hello`: состав
линии основы гостю — заново).

Правила, которые держит подпакет:
- «✍️ Вернуть запись гостю» (`rearm`) — только пока приём `serving`, гость уступил эпоху (`ro`), второй сервер не на
  связи и уступка той же эпохи; проверка и снятие факта — одним переходом под замком записи
  (`button:guest_rearm_take`), слово `takeover{rearm}` — синхронно по каналу, ответ гостя — в том же вызове не дольше
  `REARM_WAIT_S`; слово не ушло или ответа нет — факт обратно (`button:guest_rearm_undo`), отказ `no_link`; ответ
  пришёл позже — факт уже снят его переходом (`guest:rearm_done`), undo ничего не возвращает;
- основа забирала Telegram (вебхук у неё, её пульт без отдачи) — «вернуть запись» возвращает гостю и Telegram:
  `rearm_tg`, слово `tg_retake` (перед ним — `tg{go, foreign}`), на каждый `hello` до подтверждения вебхука — снова;
- приём кончился или начался заново (`in:ended`) — факты прочь; удаление пары — событие движка `unpair`;
- режима «гость только читает» и решения `allow` нет: гость, открытый кодом, пишет сразу.

Не занимается: процессом гостя (`guest/inside`), приёмом (`take`, автомат `in`), правом отвечать в Telegram
(`right`: по словам `webhook` гостя — событие `guest:webhook`), журналом гостя (подпакет журнала).

Зовут: `ops` (`rearm` → `rearm`; ресурсы `guest`, `summary`, `can` — `view`, `online`), слушатель локального канала
(класс клиента `guest` — методы `HostSide`), `right` (`guest:rearm_done` — событием по переходу строки), `take`
(`online` — сколько устройств основы у гостя, событие `hosting_started`), чтения экранов.

Сборка (`build.py` подпакета): `GuestHost(engine, ctl, session, routes, clock, mono)` — `engine: fsm.engine.Engine`
(строка `guest` в базе бота резерва; проекция `GuestHostView`), `ctl: guest.ctl.api.GuestSide` (что сказать гостю;
нет связи — `ConnectionError`), `session: session.api.Session` (`alive`), `routes` — приёмники слов гостя у соседей
(`take` — события `in`, журнал, кворум), `clock: kernel.clock.Clock`, `mono` — монотонные часы (ожидание ответа на
`takeover{rearm}`).
"""
from __future__ import annotations

from typing import Protocol

from awgbot.agent.reserve.acts.model import Rearmed
from awgbot.agent.reserve.fsm.views import GuestHostView
from awgbot.agent.reserve.res.model import Reading


class GuestHost(Protocol):
    def rearm(self) -> Rearmed:
        """«✍️ Вернуть запись гостю»: правило шапки. Отказы `RearmRefused`: `not_serving` (приёма нет), `not_ro`
        (гость не уступал), `peer_seen` (второй сервер на связи), `stale` (уступка другой эпохи или факт уже снят),
        `no_link` (слово не ушло или ответа нет за `REARM_WAIT_S`; факт возвращён). Ответ — правок гостя заменено
        (`superseded`) и имя второго сервера."""

    def online(self) -> int:
        """Устройств основы на связи у гостя (его слово `online`, память); гостя нет или не говорил — 0."""

    def view(self) -> GuestHostView:
        """Проекция строки `guest` (то же, что `engine.view(GuestHostView)`)."""

    def reading(self) -> Reading | None:
        """Гость уступил эпоху и не пишет — под какой эпохой и с какого момента (ресурсы `guest`, `can`); нет —
        `None`."""

    def running(self) -> bool:
        """Гостевой экземпляр на связи по локальному каналу (его `hello` в этом процессе, `bye` не было)."""


__all__ = ["GuestHost"]
