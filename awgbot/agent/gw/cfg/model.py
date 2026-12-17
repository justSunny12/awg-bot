"""model.py — типы договора gw.cfg: документ конфигурации сервера на шлюзе.

Документ проверяется целиком до первого действия (`wire.gwchan.check_conf.check_doc`), разделы применяются в порядке
`wire.gwchan.doc.SECTIONS` (имя сервера → env + link → почта → наблюдение → администратор → бот → аплинк; у
шлюза без аплинка бот — после аплинка). Почта и наблюдение — всегда молча (их источник — сервер). Правило «молча или
вопрос» остальных: стоящее-заглушка или совпало — молча; своё и отличается — вопрос (`gw.ask`); «оставить своё» помнится по отпечатку; администратор молча не меняется никогда;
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
# не то, что было, — человеку нельзя говорить «вернул прежнюю». `env_settled` — итог, который ждал долга перевыставления
# обвязки (памятка документа `owed`), сложился: такт снял долг, на шлюзе всё как в документе.
# `mail_gone` — сервер прислал «ящика нет»: ящик шлюза снят (почта шлюза задаётся на сервере AWG).
DocNote = Literal["env_failed", "env_unreverted", "env_settled", "mail_ok", "mail_check_failed", "mail_gone", "bot_failed",
                  "uplink_recovered",
                  "uplink_recover_failed", "uplink_emergency", "uplink_emergency_same", "uplink_refused",
                  "uplink_reverted", "uplink_revert_failed", "uplink_revert_pending", "uplink_busy"]


@dataclass(frozen=True)
class Note:
    """Пояснение итога документа: код, текст системы (пусто — нет) и о чём оно — имена строчными (`env_failed`:
    строки настроек обвязки, которые прислал сервер и которые не применились; `env_unreverted`: разделы `env`,
    `link`, чьё прежнее значение не вернулось). Причина пояснения (пусто — не названа): у `env_failed`,
    `env_unreverted`, `bot_failed` — код, о чём он и число причины раздела из ответа серверу (`Reason.c`, `k`, `n`); у
    `uplink_refused`, `uplink_revert_failed` — код причины обвязки (`UplinkPut.why`, у невернувшегося — `back_why`)."""
    code: DocNote
    detail: SysText = ""
    names: tuple[str, ...] = ()
    reason: Annotated[str, Max(32)] = ""             # код провода (`CfgWhy`) или код обвязки (`UplinkPut.why`)
    key: Annotated[str, Max(64)] = ""                # `Reason.k` (≤ `wire.gwchan.reasons.K_MAX`)
    n: Annotated[int, Min(0)] = 0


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


Asked = Literal["uplink", "admin"]               # разделы с вопросом и памяткой «оставить своё»

UPLINK_DEAD_S: Final = 600                       # аплинк без свежего рукопожатия столько подряд — аварийное правило
EMERGENCY_GAP_S: Final = 600                     # аварийная постановка аплинка — не чаще

SERVER_NAME: Final = Setting("app.gateway.server_name", "", Limits("str", max=64), "agent/gateways.yaml")
SETTINGS: Final = (SERVER_NAME,)

__all__ = ["Asked", "DocNote", "Document", "EMERGENCY_GAP_S", "Note", "SERVER_NAME", "SETTINGS", "SectionDone",
           "SectionState", "UPLINK_DEAD_S"]
