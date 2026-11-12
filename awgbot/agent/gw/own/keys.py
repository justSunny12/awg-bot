"""keys.py — ключи состояния своих списков шлюза: те же, что писали прежние сборки
(литералами: их видит сторож реестра владения)."""
from __future__ import annotations

from typing import Final

_OWN_BASE_KEY: Final = "gw_own_base"            # последний применённый канон: {gen, ver, hash, items}
_OWN_PENDING_KEY: Final = "gw_own_pending"      # свои правки, ещё не в каноне: {run, n, ev, sent_at}
_OWN_FP_KEY: Final = "gw_own_fp"                # отпечаток файлов на момент последней сверки
_OWN_ERR_KEY: Final = "gw_own_err"              # хвост ошибки последнего применения
_OWN_NUDGE_KEY: Final = "gw_own_nudge"          # «отказ с … / просили повтор в …» — просьба к серверу прислать канон снова
_OWN_REJ_KEY: Final = "gw_own_rej"              # что сервер отверг из последнего пакета: [[домен, причина]]
_OWN_DEFER_KEY: Final = "gw_own_defer"          # канон, отложенный из-за обвязки старого образца
