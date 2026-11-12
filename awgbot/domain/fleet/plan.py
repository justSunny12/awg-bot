"""plan.py — часть пакета fleet (см. __init__): выпуск набора, версии ролей в
выпуске, цель кнопки, участники и план для экрана и диалога — переходник над
модулем набора агента (`awgbot/agent/updates/fleet/_plan.py`, там же правила).

`role_target` — тот же объект, что у модуля. Прежние методы отвечают прежними
словарями — тем, что показывает бот: модуль отдаёт причины хода и шлюзов, почему
ход стоит и «что перестанет работать в паре» данными, слова к ним строятся здесь,
в момент показа (words.py, прежние функции текста резерва).
"""
from __future__ import annotations

from typing import Optional

from awgbot.agent.updates.fleet._plan import role_target  # noqa: F401

from .words import Words


def _run(words: Words, run: dict) -> dict:
    run = dict(run or {})
    for key in ("reason", "reason_main"):
        if key in run:
            run[key] = words.stored(run[key])
    return run


def _row(words: Words, row: dict) -> dict:
    st = row.get("upd_state")
    if not st or "error" not in st:
        return row
    return {**row, "upd_state": {**st, "error": words.stored(st["error"])}}


def _worded(d: dict) -> dict:
    """План модуля — словами для бота: причины хода и шлюзов, ожидание хода,
    «что перестанет работать в паре»."""
    words = Words()
    out = dict(d)
    if "run" in out:
        out["run"] = _run(words, out["run"])
    if "gateways" in out:
        out["gateways"] = [_row(words, g) for g in out["gateways"]]
    if "wait" in out:
        out["wait"] = words.wait(out["wait"])
    if "pair_after" in out:
        shift = out["pair_after"]
        if shift:
            from awgbot.domain.services.reserve import compat_after
            out["pair_after"] = compat_after.text(shift)
        else:
            out["pair_after"] = ""
    return out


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
        return _worded(self.agent.fleet.plan(target))

    def fleet_run_plan(self) -> dict:
        """План для живого сообщения хода: цель — тег хода."""
        return _worded(self.agent.fleet.run_plan())

    def fleet_progress(self):
        """{"tag", "n", "total"} — строка главной, пока идёт ход; иначе None."""
        return self.agent.fleet.progress()

    def fleet_card(self, slot_id: int) -> dict:
        """Шлюз в наборе для карточки слота: строка плана, выпуск набора, ход."""
        d = self.agent.fleet.card(slot_id)
        if not d:
            return d
        words = Words()
        return {**d, "row": _row(words, d["row"]), "run": _run(words, d["run"])}
