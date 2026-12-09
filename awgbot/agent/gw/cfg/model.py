"""model.py — типы договора gw.cfg: документ конфигурации сервера на шлюзе.

Документ проверяется целиком до первого действия (`wire.gwchan.check_conf.check_doc`), разделы применяются в порядке
`wire.gwchan.doc.SECTIONS` (имя сервера → env + link → почта → администратор → бот → аплинк; у
шлюза без аплинка бот — после аплинка). Правило «молча или вопрос»: стоящее-заглушка или совпало — молча; своё и
отличается — вопрос (`gw.ask`); «оставить своё» помнится по отпечатку; администратор молча не меняется никогда;
аплинк молча — только ключи признания, первый аплинк шлюза, подключённого командой, и аварийно (заглушки у аплинка
нет: аплинка нет, а шлюз не подключался командой, — вопрос). Ответ серверу — `cfg_ack` в очередь канала; причины
кодами `wire.gwchan.reasons.CfgWhy` (внутренние коды `gw.host.ApplyWhy` переводятся в коды провода). В `applied`
идут и разделы, совпавшие со стоящим: сервер по ним сверяет, что дошло.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.settings.model import Limits, Setting
from awgbot.agent.wire.gwchan.doc import Print, SectionName
from awgbot.proto.types import Max, Min, Moment, SysText

SectionState = Literal["applied", "waiting", "declined", "failed"]

# пояснение итога документа — строкой события `evt_gateway_cfg_applied.notes` (слова ставит бот шлюза). Аплинк, который
# документ ставил молча (первый аплинк, аварийно), и не встал — исходом транзакции: скрипт не принял / не поднялся,
# прежний на месте / прежний не вернулся / откат отложен (доведёт такт) / обвязка занята, ничего не тронуто.
# Транзакция env + link не встала, и откат не вернул прежнее (`env_unreverted` вместо `env_failed`): на шлюзе стоит
# не то, что было, — человеку нельзя говорить «вернул прежнюю».
DocNote = Literal["env_failed", "env_unreverted", "mail_ok", "mail_check_failed", "bot_failed", "uplink_recovered",
                  "uplink_recover_failed", "uplink_emergency", "uplink_emergency_same", "uplink_refused",
                  "uplink_reverted", "uplink_revert_failed", "uplink_revert_pending", "uplink_busy"]


@dataclass(frozen=True)
class Note:
    """Пояснение итога документа: код, текст системы (пусто — нет) и о чём оно — имена строчными (`env_failed`:
    строки настроек обвязки, которые прислал сервер и которые не применились; `env_unreverted`: разделы `env`,
    `link`, чьё прежнее значение не вернулось)."""
    code: DocNote
    detail: SysText = ""
    names: tuple[str, ...] = ()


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
