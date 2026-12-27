"""refusals.py — отказы Bot API с кодом 400, которые узнаются только по тексту описания: своего кода у них нет.

Слова Telegram — здесь и больше нигде: сменит он их — правится одно место. Какой набор отказов что значит, решает
вызывающий и составляет его из имён сам: «сообщения нет» и «не правится» для показа одно и то же, а для учёта — разное.
Имена — в нижнем регистре: `MESSAGE_ID_INVALID` Telegram пишет прописными, и описание, где ждут `BAD_ID`, приводят к
нижнему до сравнения.
"""
from __future__ import annotations

from typing import Final

SAME: Final = "message is not modified"             # правка без изменений: сообщение уже такое
EDIT_GONE: Final = "message to edit not found"
NOT_EDITABLE: Final = "message can't be edited"
BAD_ID: Final = "message_id_invalid"
DELETE_GONE: Final = "message to delete not found"
UNDELETABLE: Final = "can't be deleted"             # сообщение старше 48 часов

__all__ = ["BAD_ID", "DELETE_GONE", "EDIT_GONE", "NOT_EDITABLE", "SAME", "UNDELETABLE"]
