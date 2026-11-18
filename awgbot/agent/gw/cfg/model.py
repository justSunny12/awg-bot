"""model.py — типы договора gw.cfg: документ конфигурации сервера на шлюзе.

Документ проверяется целиком до первого действия (`wire.gwchan.check_conf.check_doc`), разделы применяются в порядке
`wire.gwchan.doc.SECTIONS` (имя сервера → env + link → почта → администратор → бот → аплинк → резерв → кворум; у
шлюза без аплинка бот — после аплинка). Правило «молча или вопрос»: стоящее-заглушка или совпало — молча; своё и
отличается — вопрос (`gw.ask`); «оставить своё» помнится по отпечатку; администратор молча не меняется никогда;
аплинк молча — только ключи признания и аварийно. Ответ серверу — `cfg_ack` в очередь канала; причины кодами
`wire.gwchan.reasons.CfgWhy` (внутренние коды `gw.host.ApplyWhy` переводятся в коды провода).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.settings.model import Limits, Setting
from awgbot.agent.wire.gwchan.doc import Print, SectionName
from awgbot.proto.types import Max, Min, Moment, SysText

SectionState = Literal["applied", "waiting", "declined", "failed"]

# пояснение итога документа — строкой события `evt_gateway_cfg_applied.notes` (слова — `render/gateway/doc.py`)
DocNote = Literal["env_failed", "mail_ok", "mail_check_failed", "bot_failed", "uplink_recovered",
                  "uplink_recover_failed", "uplink_emergency", "uplink_emergency_same", "uplink_failed",
                  "reserve_up", "reserve_reup", "reserve_removed", "reserve_link_failed", "quorum_failed"]


@dataclass(frozen=True)
class Note:
    """Пояснение итога документа: код и текст системы (пусто — нет)."""
    code: DocNote
    detail: SysText = ""


@dataclass(frozen=True)
class SectionDone:
    name: SectionName
    state: SectionState


@dataclass(frozen=True)
class Document:
    """Последний применённый документ: поколение, отпечаток, имя сервера для показа (настройка
    `app.gateway.server_name`, иначе из документа; пусто — слово ставит показ), что с разделами, когда применён."""
    gen: Annotated[int, Min(0)]
    digest: Print
    server_name: Annotated[str, Max(64)]
    sections: tuple[SectionDone, ...]
    at: Moment | None


Asked = Literal["uplink", "admin", "mail"]       # разделы с вопросом и памяткой «оставить своё»

UPLINK_DEAD_S: Final = 600                       # аплинк без свежего рукопожатия столько подряд — аварийное правило
EMERGENCY_GAP_S: Final = 600                     # аварийная постановка аплинка — не чаще

SERVER_NAME: Final = Setting("app.gateway.server_name", "", Limits("str", max=64), "agent/gateways.yaml")
SETTINGS: Final = (SERVER_NAME,)

__all__ = ["Asked", "DocNote", "Document", "EMERGENCY_GAP_S", "Note", "SERVER_NAME", "SETTINGS", "SectionDone",
           "SectionState", "UPLINK_DEAD_S"]
