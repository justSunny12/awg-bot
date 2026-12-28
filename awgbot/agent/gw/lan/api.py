"""api.py — договор gw.lan.

Модуль объявляет ядру (`gw/lan/build.py` → `Built`): такт `gw.lan.lists` (раз в `LISTS_EVERY_S`, сдвиг 40 %, первый
— через 2–5 мин; ходит в сеть). Пока фиды возит канал, такт никуда не ходит: фиды из канала однажды применены и
сессия жива — молчит, сколько бы сервер ни молчал (он шлёт фиды, только когда они меняются); сессии нет — молчит
ещё `FEEDS_FRESH_S` от последнего контакта канала по фидам (применение, `lists_ok` того же отпечатка, закрытие
сессии), дальше снова качает сам. Вызов `lists_refresh` качает всегда. Часть канала (`gw/lan/serves.py::Part`): слова `lists`, `lists_part`, `lists_ok`, ответ
`lists_ack` (причина — `wire.gwchan.reasons.ListsWhy`), поле `hello.lists_hash`; фиды кладёт служба хоста
(`lan.feed_put`) после сверки отпечатка (`wire.gwchan.link.feeds_hash`) и потолков размера. Выпускает
`evt_gateway_transit_lists_failed`.
"""
from __future__ import annotations

from typing import Final, Protocol

from awgbot.agent.access.model import ADMINS, ON_HOST, internal, rule
from awgbot.agent.gw.host.model import Probe
from awgbot.agent.gw.lan.model import Lists, Router, Transit
from awgbot.agent.gw.model import Check
from awgbot.proto.ops import act, read


class Api(Protocol):
    @read
    @rule(ADMINS, via=ON_HOST)
    def state(self) -> Transit | None:
        """VPN-транзит по последнему такту; выключен (в юните нет режима) — `None`. Мгновенная."""

    @read(time="script")
    @rule(ADMINS, via=ON_HOST)
    def router(self) -> Router:
        """Подсеть и адрес шлюза для рецепта роутера и подсети, в которых он стоит, — их знает только шлюз. Хост."""

    @act(time="script")
    @rule(ADMINS, via=ON_HOST)
    def lists_refresh(self) -> Lists:
        """Обновить списки сейчас (кнопка; тело такта то же, но кнопка качает и тогда, когда фиды возит канал). Счёт
        провалов подряд ведётся и здесь: ручной успех его сбрасывает, ручной провал засчитывается; событие
        `evt_gateway_transit_lists_failed` кнопка не выпускает — только такт, чей провал стал `FAILS_TO_TELL`-м
        подряд. Задание списков уже идёт — `Lists(ok=False, why="busy")`, счёт не трогается. Долгая (до 600 с)."""

    @act(time="script")
    @internal
    def observe(self, probe: Probe) -> tuple[Transit | None, tuple[Check, ...]]:
        """Шаг такта монитора: снять состояние и проверки группы `lan` (скрипт списков — каждым тактом по признаку
        службы хоста `ListsState.lists_helper`, не узнан — `ok=None`; транзит, резолвер, апстрим по статистике
        резолвера без запроса наружу, таблица, списки, трафик и DNS с роутера), запомнить своей короткой
        транзакцией после всех обращений к службе хоста. Счётчики — разностью с прошлым тактом. Интерфейс локальной
        сети, причина неприменённого раздела и адрес шлюза — из `probe.plumbing`, строки юнита — из `probe.env` (обход
        `gw.host` того же такта; своего чтения строк юнита в такте нет). Строки юнита не прочитаны (`probe.env` —
        `None`) — прежний транзит и одна проверка `transit` `ok=None` (`unread`), а не «выключен». Хост."""


_ALL: Final = frozenset({"state", "router", "lists_refresh", "observe"})
SERVED: Final = {"gateway": _ALL}
