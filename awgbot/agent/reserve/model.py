"""model.py — типы договора модуля reserve (роль сервера).

Два сервера AWG держат пользователей друг друга: пока свой сервер недоступен или
обслуживается, его пользователей и бота несёт второй. Договор отвечает соседним
модулям своего процесса на то, что им нужно знать о паре: можно ли сейчас трогать
хост, что изменит обновление, какие разделы документа получает шлюз, годится ли
запасной слот. Ответы — фактами и кодовыми словами; слова для человека рисует
тот, кто их показывает.

Виды экранов раздела «🛟 Резерв» и экрана администратора второго сервера —
`views/model.py`, ответы действий раздела — `acts/model.py`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.slots.model import SlotId
from awgbot.proto.types import Max, Min, Moment

PeerName = Annotated[str, Max(64)]                       # имя второго сервера; пусто — пары нет
Version = Annotated[str, Max(24)]                        # выпуск или линия совместимости, как их показывают; пусто — неизвестно

# ── можно ли трогать хост ────────────────────────────────────────────────────
# away — мои пользователи и бот сейчас у второго сервера: код и данные менялись бы мимо них;
# hosting — у меня пользователи и бот второго сервера: код и данные менялись бы под гостем
AwayWhy = Literal["away", "hosting"]


@dataclass(frozen=True)
class AwayVerdict:
    """Можно ли начинать действие над хостом. `why` — `None`: можно (пары нет или
    каждый дома)."""
    why: AwayWhy | None
    peer: PeerName


@dataclass(frozen=True)
class Refusal:
    """Запись решения отвергнута базой: эпоха решений сейчас у второго сервера
    (пользователи у него) — действие отложено до возврата."""
    why: Literal["away"]
    peer: PeerName


# ── обновление и пара ────────────────────────────────────────────────────────

@dataclass(frozen=True)
class AfterVersion:
    """Что перестанет работать в паре, когда этот сервер перейдёт на выпуск
    `version` с линией совместимости `floor`. `out` — «мои пользователи — ко
    второму», `inn` — «его — ко мне» (оба — только то, что работает сейчас);
    `line` — причина в разных линиях; `back` — цель старше установленного."""
    out: bool
    inn: bool
    line: bool
    back: bool
    peer: PeerName
    version: Version
    floor: Version
    peer_version: Version
    peer_floor: Version


# ── строка резерва в статусе ─────────────────────────────────────────────────
# ready — переехать можно сейчас или резерв несёт пользователей; wait — не готов или идёт ход; down — недоступен
MainDot = Literal["ready", "wait", "down"]
MainVariant = Literal[
    "leaving",               # мои пользователи переезжают
    "away",                  # второй сервер несёт моих пользователей и бот (`at` — с какого момента)
    "returning",             # мои пользователи возвращаются
    "relay_home",            # вернулись, пересылка хвоста (`at` — до какого момента)
    "hosting",               # пользователи и бот второго сервера у меня (`at` — с какого момента)
    "relay_guest",           # его пользователи вернулись, пересылка (`at` — до какого момента)
    "down",                  # линк пары молчит (`at` — с какого момента)
    "offline",               # сессия была и оборвалась
    "never",                 # связи ещё не было
    "not_ready",             # направление не готово (`why` — причина)
    "ready",                 # готов (`at` — от какого момента данные для переезда)
]


@dataclass(frozen=True)
class MainStatus:
    """Строка резерва для статуса. `why` — причина неготовности словами матрицы
    готовности: кодами она заговорит вместе с экранами резерва."""
    peer: PeerName
    dot: MainDot
    variant: MainVariant
    at: Moment | None = None
    why: Annotated[str, Max(300)] = ""


# ── шлюзы и пара ─────────────────────────────────────────────────────────────
SectionText = Annotated[str, Min(2), Max(64 * 1024)]     # раздел документа шлюза — текстом JSON, как он едет шлюзу


@dataclass(frozen=True)
class GwSections:
    """Разделы документа слота от пары: постоянный линк шлюза к зоне второго
    сервера с долей ключа переезда и зонды голосования. `None` — раздела нет:
    пары нет, стороны зоны для слота нет, шлюз не в составе голосующих."""
    reserve: SectionText | None
    quorum: SectionText | None


View = Literal["see", "sus", "uns", "new", "held"]       # взгляд шлюза на сервер своей линии


@dataclass(frozen=True)
class GwView:
    """Поле кворума из снимка шлюза: взгляд на сервер, с какого момента, поколение
    состава, известная эпоха и многочлен точки; `given` — точка отдана кандидату
    (какого многочлена и когда)."""
    view: View
    since: Annotated[str, Max(40)]
    generation: Annotated[int, Min(0)]
    epoch: Annotated[int, Min(0)]
    polynomial: Annotated[int, Min(0)]
    print: Annotated[str, Max(16)] = ""
    given_polynomial: Annotated[int, Min(0)] = 0
    given_at: Annotated[str, Max(40)] = ""
    given_print: Annotated[str, Max(16)] = ""


GatewayChange = Literal["removed", "replaced"]           # шлюз снят или в слоте другое устройство

# ── запасной слот ────────────────────────────────────────────────────────────
# guest — «шлюзы резерва» у гостевого экземпляра; host — «шлюзы второго сервера» у хоста зоны;
# peer — слот доступа через шлюзы второго сервера; none — обычный слот
SpareKind = Literal["none", "guest", "host", "peer"]
ProbeVerdict = Literal["ok", "path", "down"]             # ходит наружу / отвечает, но наружу не пройти / не отвечает
# почему запасного доступа через второй сервер нет: off — его администратор выключил; no_gw — у него нет
# шлюзов; rt_off — доступ через шлюзы у него не задействован; down — его шлюз не отвечает; peer — он сам
# ходит через шлюзы этого сервера; wait — он ещё не ответил
NoBackupWhy = Literal["off", "no_gw", "rt_off", "down", "peer", "wait"]


@dataclass(frozen=True)
class Spare:
    """Запасной слот глазами пары. `verdict` — зонд наружу через таблицу слота (у
    обычного слота — `None`: его меряет маршрутизация); запасной не липкий — уступает
    ожившему своему слоту. `no_backup` — почему запасного доступа через второй
    сервер нет (`None` — есть или говорить не о чем)."""
    kind: SpareKind
    verdict: ProbeVerdict | None
    no_backup: NoBackupWhy | None


# Причины отказа `failed` (`data.why`)
NO_PAIR: Final = "no_pair"                               # пары нет
NO_SLOT: Final = "no_slot"                               # такого слота нет


__all__ = [
    "AfterVersion", "AwayVerdict", "AwayWhy", "GatewayChange", "GwSections", "GwView", "MainDot", "MainStatus",
    "MainVariant", "NO_PAIR", "NO_SLOT", "NoBackupWhy", "PeerName", "ProbeVerdict", "Refusal", "SectionText",
    "SlotId", "Spare", "SpareKind", "Version", "View",
]
