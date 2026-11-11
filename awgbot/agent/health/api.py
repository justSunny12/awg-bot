"""api.py — договор модуля health: здоровье хоста.

Что о хосте известно, клиенту отдаётся из состояния последнего такта — без
обращения к службе хоста на каждый показ. Сколько устройств на связи — у
модуля трафика; экран складывает оба ответа сам.
"""
from __future__ import annotations

from typing import Protocol

from awgbot.agent.health.model import HealthNote, HostStatus, Metrics, ResourceNote
from awgbot.proto.ops import act, read
from awgbot.proto.types import Moment


class Api(Protocol):
    @read
    def status(self) -> HostStatus:
        """Здоровье хоста по состоянию последнего такта."""

    @read
    def server_ok(self, live: bool = False) -> bool:
        """Отвечает ли служба AWG: из состояния последнего такта; `live` —
        спросить службу хоста сейчас. Пока переезд на новый интерфейс ждёт
        перезапуска — считается живой: перезапуск уже назначен."""

    # ── действия администратора ──────────────────────────────────────────────
    @act
    def refresh(self) -> HostStatus:
        """Обновить состояние сейчас, не дожидаясь такта: живость, метка старта,
        замер ресурсов."""

    @act(time="script")
    def restart_awg(self) -> None:
        """Перезапустить службу AWG: соединения пользователей рвутся. Служба
        хоста отказала — `unavailable`."""

    # ── для тактов агента ────────────────────────────────────────────────────
    @act
    def observe(self, ok: bool) -> list[HealthNote]:
        """Замер живости от такта: смена состояния — «упала» или «поднялась»;
        непрерывный простой дольше порога — раз за эпизод «не поднимается»."""

    @act
    def resources(self, metrics: Metrics, warmup: bool = False) -> list[ResourceNote]:
        """Замер ресурсов от такта: серии превышений и нормы. `warmup` — первый
        замер процесса: серий не двигает. Тревоги по ресурсам выключены в
        настройках — пусто."""

    @act
    def started_put(self, mark: Moment) -> bool:
        """Метка старта службы AWG от такта; `True` — она сменилась: служба
        перезапускалась мимо агента."""
