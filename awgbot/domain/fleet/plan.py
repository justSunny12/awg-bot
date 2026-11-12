"""plan.py — часть пакета fleet (см. __init__): выпуск набора, версии ролей в
выпуске, цель кнопки, участники и план для экрана и диалога — переходник над
модулем набора агента (`awgbot/agent/updates/fleet/_plan.py`, там же правила).

`role_target` — тот же объект, что у модуля. Прежние методы отвечают прежними
словарями; строка «что перестанет работать в паре» плана — прежними словами
(их строит порт резерва).
"""
from __future__ import annotations

from typing import Optional

from awgbot.agent.updates.fleet._plan import role_target  # noqa: F401


class FleetPlanMixin:
    """Выпуск набора, участники, цель и план."""

    # ── выпуски ──────────────────────────────────────────────────────────────

    def fleet_releases(self) -> Optional[list]:
        """Сохранённый список выпусков (без сети) или None — проверки не было."""
        return self.agent.fleet.releases()

    def fleet_release_of(self, tag: str):
        return self.agent.fleet.release_of(tag)

    def fleet_server_release_build(self) -> bool:
        return self.agent.fleet.server_release_build()

    def fleet_release(self) -> str:
        """Выпуск набора — тег («v3.4.0»); пусто — сервер не на сборке из
        выпуска или выпуски ещё не проверялись (набора нет)."""
        return self.agent.fleet.release()

    def fleet_gw_target(self, release: str = ""):
        """Версия агента в выпуске (Release) или None — шлюзы выпуск не трогает."""
        return self.agent.fleet.gw_target(release)

    def fleet_pick(self, installed: tuple, releases: list, ceiling) -> Optional[object]:
        """Цель кнопки по списку (зовёт выбор цели под замком, selfupdate/cache.py)."""
        return self.agent.fleet.pick(installed, releases, ceiling)

    def fleet_target(self):
        """Цель кнопки без сети — по сохранённому списку; None — обновлять не на что."""
        return self.agent.fleet.target()

    # ── шлюзы ────────────────────────────────────────────────────────────────

    def fleet_gateway_versions(self) -> set:
        """Версии агентов всех слотов (кортежи) — их выпуски хранит кэш выпусков."""
        return self.agent.fleet.gateway_versions()

    def fleet_gateways(self) -> list[dict]:
        """Слоты для набора, по порядку хода: резервные (по номеру), активный последним."""
        return self.agent.fleet.gateways()

    def fleet_server_step(self, target):
        """(ступень сервера, нужны ли сначала шлюзы) к его версии в выпуске target."""
        return self.agent.fleet.server_step(target)

    # ── план для экрана и диалога ───────────────────────────────────────────

    def fleet_plan(self, target=None) -> dict:
        """Что покажут раздел и диалог: выпуск набора, цель, строки хостов.
        target — Release цели или None (раздел «актуально»)."""
        return self.agent.fleet.plan(target)

    def fleet_run_plan(self) -> dict:
        """План для живого сообщения хода: цель — тег хода."""
        return self.agent.fleet.run_plan()

    def fleet_progress(self):
        """{"tag", "n", "total"} — строка главной, пока идёт ход; иначе None."""
        return self.agent.fleet.progress()

    def fleet_card(self, slot_id: int) -> dict:
        """Шлюз в наборе для карточки слота: строка плана, выпуск набора, ход."""
        return self.agent.fleet.card(slot_id)
