"""api.py — договор gw.own.

Модуль объявляет ядру (`gw/own/build.py` → `Built`): долгую задачу `gw.own.fill` (догрузка адресов новых доменов
после подтверждения канона: `lan.domain_fill` по одному, следующая ждёт предыдущую). Сверка файлов — шаг такта
монитора (`observe`), своего расписания нет. Часть канала (`gw/own/serves.py::Part`): исходящее `own_ev`, входящие
`own_set` (канон применяется, только когда все свои правки в нём учтены), ответ `own_ack` (причина —
`wire.gwchan.reasons.OwnWhy`), поле `hello.own_hash`. Событий не выпускает (состояние видно в мониторе).

Канон, не применённый из-за поломки на шлюзе (запись входного файла помощнику; файлов своих списков ещё нет),
шлюз просит прислать снова сам — словом `own_ev` без правок, когда канал говорит, что пора
(`gw.channel.retry_due("own")`; при «файлов нет» — только когда файлы легли): сервер за сессию тот же канон второй
раз сам не шлёт. До первого канона правки серверу не идут — первый канон забирает весь свой список правками `init`.
"""
from __future__ import annotations

from typing import Final, Protocol

from awgbot.agent.access.model import ADMINS, ON_HOST, internal, rule
from awgbot.agent.gw.mon.model import Check
from awgbot.agent.gw.own.model import Cmd, Domains, Edited, Item, Own
from awgbot.proto.ops import act, read


class Api(Protocol):
    @read
    @rule(ADMINS, via=ON_HOST)
    def state(self) -> Own:
        """Свои списки и их синхронизация по последней сверке. Мгновенная."""

    @read(time="script")
    @rule(ADMINS, via=ON_HOST)
    def items(self) -> list[Item]:
        """Свои домены — со слов хоста (`lan.domain_list`). Не прочитались — отказ общей формы (а не пустой
        список: «не узнать ≠ нет»). Хост."""

    @act(time="script")
    @rule(ADMINS, via=ON_HOST)
    def edit(self, cmd: Cmd, domains: Domains) -> Edited:
        """Добавить в туннель, напрямую или убрать — одним действием: правка помощником (`lan.domain_edit` →
        `job.wait` → `lan.domain_result`), сверка файлов, правки серверу сейчас, если сессия открыта (нет — уйдут
        при подключении). Ввод чистится, как его всегда чистил помощник: схема, путь и `www.` срезаются, регистр —
        строчный; что после этого не домен по правилу провода (`wire.gwchan.ownlists.valid_domain`; адрес IPv4 —
        тоже не домен), получает исход `not_domain` и никуда не уходит, остальные домены правки применяются. `tail` пуст, когда синхронизация выключена, сверка новых правок не нашла или сервер
        сказал, что других шлюзов нет. Отказы: `failed{why: no_helper}`, `failed{why: not_written, broken, detail}`,
        `busy{why: job}`. Долгая (до 150 с)."""

    @act(time="script")
    @internal
    def observe(self) -> tuple[Own, tuple[Check, ...]]:
        """Шаг такта монитора: сверка файлов с базой и очередью (правка мимо агента — правкой в очередь и серверу),
        отложенный канон (обвязка обновилась) — применить, состояние и проверка группы `own`. Хост."""


_ALL: Final = frozenset({"state", "items", "edit", "observe"})
SERVED: Final = {"gateway": _ALL}
