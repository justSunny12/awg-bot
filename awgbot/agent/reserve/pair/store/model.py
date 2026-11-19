"""model.py — типы строки пары и месячного итога трафика через второй сервер (`pair/store`), форма записи
приглашения в строке автомата `pair`.

Строка пары (`reserve_peer`, одна на сервер) — то, что переживает перезапуск и остаётся, пока пара есть: имя и
собственный адрес второго сервера, имя его бота, линк пары (интерфейс, подсеть /30, порты), роль в линке
(пригласивший слушает, принявший подключается). Ключей в строке нет: ключи линка — в конфиге линка у службы хоста,
ключи переезда — `pair/keys`. Администратора второго сервера в строке нет: роль `peer_admin` ведёт `identity`.

Приглашение и подключение к чужому — не строка пары, а поле `invite` строки автомата `pair` (`pair.model.Data`):
форма записи — `Invitation` ниже. Ключ принимающей стороны (`peer_priv`) и строка приглашения (`token`) — секреты:
в события, отказы и ресурсы экранов не идут.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.reserve.model import Host, PeerName
from awgbot.proto.types import Addr4, Bytes, Hidden, IfName, Max, Min, Moment, Net4, Port

Role = Literal["inviter", "acceptor"]    # пригласивший слушает на своём адресе /30, принявший подключается
Dir = Literal["out", "in"]               # out — мои пользователи у второго сервера; in — его у меня
Month = Annotated[str, Min(7), Max(7)]   # «ГГГГ-ММ»
BotName = Annotated[str, Max(64)]        # имя бота второго сервера (`@…` без знака); пусто — не назвал

MONTHS_KEEP: Final = 12                  # месяцев итога трафика в ресурсе экрана (таблица хранит все)


@dataclass(frozen=True)
class Peer:
    """Строка пары. `link` — интерфейс линка пары; `cidr` — его /30 (принявший — первый хост, пригласивший —
    второй: `wire.pair.words.pair_hosts`); `pair_port` — свой порт линка, `peer_port` — порт второй стороны;
    `role` — роль в линке (пригласивший — слушатель канала пары); `host` — собственный адрес второго сервера для
    пользователей, как он его назвал (имя или адрес); `bot` — имя его бота."""
    name: PeerName
    host: Host
    link: IfName
    cidr: Net4
    pair_port: Port
    peer_port: Port
    role: Role
    bot: BotName
    created: Moment


@dataclass(frozen=True)
class PeerPut:
    """Точечная правка строки пары по слову второй стороны (`st`, `pair_eph`, `pair_hello`): поле `None` — не
    трогать."""
    name: PeerName | None = None
    host: Host | None = None
    bot: BotName | None = None
    peer_port: Port | None = None


@dataclass(frozen=True)
class MonthRow:
    """Итог трафика через второй сервер за закрытый месяц и направление (`reserve_traffic_monthly`, одна строка на
    месяц и направление; повтор — замена): принято (`rx`), отдано (`tx`), когда закрыт."""
    month: Month
    dir: Dir
    rx: Bytes
    tx: Bytes
    at: Moment


# ── форма записи приглашения (поле `invite` строки автомата `pair`) ──────────
InviteState = Literal["waiting", "connected", "accepted", "closing"]
# почему приглашение закрывается (`closing`, событие сопряжения): cancel — кнопка «⬅️ Отменить»; code — третий
# неверный код; expired — срок вышел; same_base — база второго сервера — копия этой; release — линии разные; nogw —
# ни у одной стороны нет шлюза; gone, sessions, bad, busy, own, not_ready, awg_gen, form — отказ пригласившего
# принявшему (`pair_refused{code}`)
CloseWhy = Literal["cancel", "code", "expired", "same_base", "release", "nogw", "gone", "sessions", "bad", "busy",
                   "own", "not_ready", "awg_gen", "form"]
Hex = Annotated[str, Max(64)]
Secret = Annotated[str, Max(4096), Hidden()]


@dataclass(frozen=True)
class Rekey:
    """Новые ключи линка, выпущенные пригласившим к `pair_ok` (`link.pair_rekey_stage`): открытый ключ своей стороны
    — по нему сверяется повторный `pair_ok` той же сессии; ключи второй стороны уехали конвертом и здесь не
    хранятся."""
    pub: Hex
    at: Moment


@dataclass(frozen=True)
class Invitation:
    """Идущее приглашение (`role = inviter`) или подключение к чужому (`acceptor`). `id` — номер приглашения (16
    hex; ключ живого сообщения `invite:<id>` у бота); `expires` — срок из строки приглашения; `sessions` —
    сколько сессий сопряжения подключалось (пригласивший; не больше `pair.model.SESSIONS_MAX`); `attempts` —
    неверных кодов; `endpoints` — с каких адресов подключались; `peer`, `peer_bot`, `peer_version`, `peer_line`
    — что вторая сторона назвала о себе; `refused_peer`, `refused_version` — сервер другой линии, получивший
    `need_release`; `eph` — отпечаток разового ключа принявшего, принятого кодом (повтор `pair_hello` после кода —
    тем же ключом); `rekey` — ключи линка к `pair_ok`; `why` — причина закрытия. Секреты: `token` — строка
    приглашения (показывается один раз, у пригласившего), `peer_priv` — закрытый ключ принимающей стороны (hex)."""
    id: Annotated[str, Min(16), Max(16)]
    role: Role
    state: InviteState
    expires: Moment
    sessions: Annotated[int, Min(0)] = 0
    attempts: Annotated[int, Min(0)] = 0
    endpoints: Annotated[tuple[Host, ...], Max(8)] = ()
    peer: PeerName = ""
    peer_bot: BotName = ""
    peer_version: Annotated[str, Max(24)] = ""
    peer_line: Annotated[str, Max(24)] = ""
    refused_peer: PeerName = ""
    refused_version: Annotated[str, Max(24)] = ""
    eph: Hex = ""
    rekey: Rekey | None = None
    accepted: Moment | None = None
    why: CloseWhy | None = None
    token: Secret = ""
    peer_priv: Secret = ""


@dataclass(frozen=True)
class Addrs:
    """Адреса сторон в линке пары: свой и второй стороны (из /30 и роли). Пары нет — `None`."""
    self4: Addr4
    peer4: Addr4


__all__ = ["Addrs", "BotName", "CloseWhy", "Dir", "Hex", "Invitation", "InviteState", "MONTHS_KEEP", "Month",
           "MonthRow", "Peer", "PeerPut", "Rekey", "Role", "Secret"]
