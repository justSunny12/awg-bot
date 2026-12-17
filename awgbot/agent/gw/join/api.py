"""api.py — договор gw.join.

Подключение шлюза командой (установщик шлюза `--join` через `tools/join.py`) — действие этого модуля через агента
(терминал шлюза, пока администратора нет — правило `unclaimed`): токен — окружением команды, не аргументом в `ps`.
Агент шлюза один и тот же до и после сопряжения: перезапуска нет; адаптер Telegram включает раздел `bot` документа
(`gw.cfg`).

Модуль объявляет ядру (`gw/join/build.py` → `Built`): такт `gw.join.finish` (`OnDemand`, `wake=("gw.rekey",)`:
фаза `keyed` — переход `auto=join` закреплён, её пишет порт `gw.rekey.JoinSide.fixed()` в транзакции фиксации, —
полная обвязка `gw.host.install` до удачи, фаза `linked`). Исполняет порт `gw.rekey.JoinSide` (`gw/join/serves.py`).
Часть канала (`gw/join/serves.py::Part`): слова сессии сопряжения
(`join_eph`, `join_wrong`, `join_refused`, `join_ok`, `join_done_ok`), исходящие `join_done`, `installed` (один раз и
только в первый час после первого запуска), поля `hello` сопряжения (`join`, `eph`, `host`), порт канала из токена.
Администратор сервера становится администратором шлюза описателем из ящика `join_ok` (`identity.admin_put`) —
сопряжение и есть момент доверия. Событий на шлюзе нет: человек у терминала читает `progress`; ход в чате бота
сервера — события области «слоты».
"""
from __future__ import annotations

from typing import Final, Protocol

from awgbot.agent.access.model import ADMINS, TERMINAL, internal, rule
from awgbot.agent.gw.join.model import Phase, Progress, Token
from awgbot.proto.ops import act, read
from awgbot.proto.types import Moment


class Api(Protocol):
    @act(time="script")
    @rule(ADMINS, via=TERMINAL, unclaimed=True)
    def begin(self, token: Token) -> Progress:
        """Разобрать токен подключения (`wire.gwchan.jointoken.decode`), поднять линк на его ключах с карантинной
        таблицей (`gw.host.quarantine_put`), завести запись сопряжения; очередь ответов прошлому серверу
        (`gw.channel.queue_drop`) и присланное им (порт `needs.Past`) — прочь той же транзакцией. Тот же id,
        ход уже идёт — линк не трогается, ответ — ход. Идёт смена ключей прошлого подключения (`gw.rekey.busy()`) —
        она вытесняется. Отказы: `invalid{why: token, check}`, `failed{why: expired | version | link, need,
        detail}`. Хост."""

    @read
    @rule(ADMINS, via=TERMINAL, unclaimed=True)
    def progress(self) -> Progress | None:
        """Ход сопряжения (терминал опрашивает до конца); сопряжения нет — `None`. Мгновенная."""

    @read
    @internal
    def phase(self) -> Phase | None:
        """Фаза сопряжения — соседям (`gw.cfg`). Мгновенная."""

    @read
    @internal
    def fresh_uplink(self) -> bool:
        """Правило первого аплинка: шлюз подключён командой и код подтверждён (в том числе после конца сопряжения) —
        интерфейса аплинка ещё нет, его имя называет присланное. Зовёт `gw.cfg`. Мгновенная."""

    @act
    @internal
    def doc_applied(self) -> bool:
        """Первый документ сервера применён на постоянных ключах — сопряжение доведено (бот для этого не нужен);
        дальше — `join_done` серверу. Ответ — это был конец сопряжения. Зовёт `gw.cfg`. Мгновенная."""

    @read
    @internal
    def first_start(self) -> Moment | None:
        """Момент первого запуска после установки; не записан — `None`. Ставят шаг старта на базе от установщика
        (повторные запуски не двигают) и конец сопряжения (`doc_applied`), если отметки ещё нет. Зовёт `gw.keep`
        (правило «чистая установка»). Мгновенная."""


_ALL: Final = frozenset({"begin", "progress", "phase", "fresh_uplink", "doc_applied", "first_start"})
SERVED: Final = {"gateway": _ALL}
