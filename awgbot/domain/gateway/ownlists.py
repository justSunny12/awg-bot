"""ownlists.py — свои списки, общие для всех шлюзов, и повтор после поломки.

Тела — у модуля своих списков шлюза агента (`agent/gw/own/`); здесь прежние
имена методов и ключи состояния (литералами — их видит сторож реестра
владения). Метка запуска `_own_run` — атрибут класса: её ставят тесты, и
новый экземпляр того же процесса продолжает нумерацию правок.
"""

from __future__ import annotations

from awgbot.agent.gw.own import _nudge
from awgbot.domain.gateway.agentports_host import module


class OwnListsMixin:
    """Свои списки, общие для всех шлюзов, и повтор после поломки."""
    _OWN_BASE_KEY = "gw_own_base"            # последний применённый канон: {gen, ver, hash, items}
    _OWN_PENDING_KEY = "gw_own_pending"      # свои правки, ещё не в каноне: {run, n, ev, sent_at}
    _OWN_FP_KEY = "gw_own_fp"                # отпечаток файлов на момент последней сверки
    _OWN_ERR_KEY = "gw_own_err"              # хвост ошибки последнего применения
    _OWN_NUDGE_KEY = "gw_own_nudge"          # «отказ с … / просили повтор в …»
    _OWN_REJ_KEY = "gw_own_rej"              # что сервер отверг из последнего пакета: [[домен, причина]]
    _OWN_DEFER_KEY = "gw_own_defer"          # канон, отложенный из-за обвязки старого образца
    _NUDGE_AFTER_S = _nudge._NUDGE_AFTER_S
    _own_run: str = ""                       # метка запуска: номера правок — в её пределах

    def own_active(self) -> bool:
        return module(self, "own").own_active()

    def own_base(self) -> dict:
        return module(self, "own").own_base()

    def _own_pending_raw(self) -> dict:
        return module(self, "own").pending_raw()

    def _own_run_id(self) -> str:
        return module(self, "own").run_id()

    def _own_pending_set(self, p: dict) -> None:
        """Очередь правок; пустая хранит run и n."""
        module(self, "own").pending_set(p)

    def own_local(self) -> dict[str, str] | None:
        """{домен: вид} из файлов через скрипт; None — файлов нет."""
        return module(self, "own").own_local()

    def _own_add_events(self, changes, init: bool = False) -> list:
        """Дописать правки в pending под текущей меткой запуска; вернуть их."""
        return module(self, "own").add_events(changes, init)

    def own_unsent(self) -> bool:
        """Есть правки, которые ещё не уходили серверу в этой сессии."""
        return module(self, "own").own_unsent()

    def own_reconcile(self) -> bool:
        """Сверка файлов с базой ⊕ pending: True — нашлись новые правки."""
        return module(self, "own").own_reconcile()

    def own_pending_events(self) -> tuple[str, list]:
        """(run, события) для отправки серверу; пусто — ("", [])."""
        return module(self, "own").own_pending_events()

    def own_applied_hash(self) -> str:
        return module(self, "own").own_applied_hash()

    def own_rejected_in(self, rej) -> None:
        module(self, "own").own_rejected_in(rej)

    def apply_own_lists(self, body: dict) -> dict:
        """Канон от сервера → файлы через `sync`: {ok, hash, n, error, skipped}."""
        return module(self, "own").apply_own_lists(body)

    def own_fill(self, domains: list[str]) -> tuple[bool, str]:
        """Адреса новых доменов «в туннель» — в набор lan_vpn4 (режим fill скрипта)."""
        return module(self, "own").own_fill(domains)

    # ── повтор после поломки на шлюзе ───────────────────────────────────────

    def _nudge_note(self, key: str, err: str) -> None:
        """Запомнить время отказа (нового) или снять, если отказа нет."""
        module(self, "own").nudge_note(key, err)

    def _nudge_due(self, key: str) -> bool:
        """Пора ли просить повтор (только для поломки на шлюзе)."""
        return module(self, "own").nudge_due(key)

    def own_nudge_due(self) -> bool:
        return module(self, "own").own_nudge_due()

    def services_nudge_due(self) -> bool:
        return module(self, "own").services_nudge_due()

    def own_retry(self) -> dict | None:
        """Отложенный канон: скрипт обновился — применить; None — повторять нечего."""
        return module(self, "own").own_retry()

    def own_status(self) -> tuple[dict, list]:
        """(блок панели, проверки группы «own»)."""
        return module(self, "own").own_status()
