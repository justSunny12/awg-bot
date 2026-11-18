"""reasons.py — перевод ответа шлюза 4.2.x (`upd_ack.error`) в код причины пакета.

Шлюз 4.2.0 называет причину строкой (≤ 300 знаков). Пакет узнаёт её
по известным фразам тега ниже — по шаблону строки целиком, а не по подстроке; не узнана — `said` и строка как есть
(текстом системы). Свои слова второй половины 5.0.0 на шлюзе (их кладёт `rec42.py` в базу 4.2.0 при отказе G2–G6 и
при возврате по аренде) узнаются точно — по шаблонам `words42.GW_ERRORS` (`gw_pre` + `PreWhy`, `gw_step` +
`StepWhy`). Решений по подстроке нигде больше нет.

Фразы выпуска 4.2.0: проверки обновления, «не применилось», «занят», молчание агента (`AGENT_SILENT`), «занят: …»
ожидания, отказы скачивания (исключение `upd_apply` строкой).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from awgbot.upgrade42.model import MemberWhy, PreWhy, StepWhy

# (шаблон всей строки — re.fullmatch, код). Порядок — порядок проверки; первый совпавший решает.
PHRASES42: Final[tuple[tuple[str, MemberWhy], ...]] = (
    (r"версия не читается", "gw_version"),
    (r"v\S+ ниже версии совместимости v\S+", "gw_floor"),
    (r"GitHub не ответил: .*", "gw_github"),
    (r"агент — сборка не из выпуска \(.*\)", "gw_not_release"),
    (r"выпуска v\S+ нет на GitHub", "gw_no_release"),
    (r"метаданные v\S+ не прочитаны", "gw_meta"),
    (r"v\S+ за пропущенным выпуском v\S+", "gw_barrier"),
    (r"digest v\S+ у GitHub не совпал с названным сервером AWG", "gw_digest"),
    (r"v\S+ несёт AmneziaWG поколения \d+, у шлюза — \d+", "gw_generation"),
    (r"v\S+ нужен сервер AWG новее \(сейчас .*\)", "gw_needs_main"),
    (r"ступени до v\S+ для шлюза нет", "gw_no_step"),
    (r"занят: идёт смена ключей линка", "gw_rekey"),
    (r"занят: идёт обновление до .*", "gw_busy"),
    (r"обновление не применилось — агент на прежней версии", "gw_not_applied"),
    (r"обновление не применилось", "gw_not_applied"),
    (r"обновлённый агент не вышел на связь за 10 минут", "gw_silent_agent"),
    (r"сеть недоступна \(.*\): .*", "gw_download"),
    (r"в релизе v\S+ нет ассета .*", "gw_download"),
    (r"у ассета релиза v\S+ нет sha256-digest.*", "gw_download"),
    (r"sha256 не совпал \(.*", "gw_download"),
    (r"не удалось записать поставку: .*", "gw_download"),
)


@dataclass(frozen=True)
class Reason:
    """Причина неудачи участника: код, уточнение своих слов (`pre` у `gw_pre`, `step` у `gw_step`) и сырая
    строка (пусто — у своих слов: сырой строкой их не показывают)."""
    why: MemberWhy
    pre: PreWhy | None
    step: StepWhy | None
    os: str


def member_why(error: str) -> Reason:
    """Строка `upd_ack.error` шлюза → причина: сначала свои слова (`words42.GW_ERRORS`, точное совпадение после
    схлопывания пробелов), затем `PHRASES42`, иначе `said`. Пустая строка с состоянием отказа — `said` с пустым
    `os` (слова события: «шлюз ответил отказом без причины»)."""
    ...


__all__ = ["PHRASES42", "Reason", "member_why"]
