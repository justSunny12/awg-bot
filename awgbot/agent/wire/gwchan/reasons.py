"""reasons.py — причина отказа в словах канала: код из закрытого перечня семейства и, отдельно, текст системы.

На проводе причина — `{"c": код, "k": что именно?, "n": число?, "d": текст системы?}` (поля `cfg_ack.failed`, `lists_ack.why`,
`own_ack.why`, `peer_svc_ack.why`, `link_ack.why`, `upd_ack.why`, `rst_done.why`). Слова по коду говорит
показ (`render/gateway`, бот), текст системы — отдельной обрезанной строкой. Код, которого этот конец не
знает (более новый выпуск той же линии), — код `unknown` с тем, что прислали, в `d`: причина не теряется и
не превращается в успех. Решений по `d` нет.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal, Mapping, get_args

from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.agent.wire.gwchan.ownlists import RejectWhy

D_MAX: Final = 300                               # поле `d` (текст системы) на проводе шлюза — не длиннее;
                                                 # тип показа — proto.types.SysText, у него свой предел
K_MAX: Final = 64
UNKNOWN: Final = "unknown"

ReasonFamily = Literal["cfg", "lists", "own", "svc", "rekey", "upd", "rst"]

CfgWhy = Literal[
    # форма значений (обе стороны проверяют одинаково — check.py, check_conf.py); admin_bound — привязка из
    # описателя администратора у другого участника шлюза (отказ раздела `admin` на шлюзе)
    "not_dict", "missing_key", "too_many", "client_subnet", "admin_ips", "lan_mode", "resolver", "lan_subnets",
    "peer_net_public", "peer_net_host", "peer_net_overlap", "port", "mail_login", "mail_password", "mail_host",
    "server_name", "bot_provider", "bot_token", "extra_key", "admin_descriptor", "admin_bound", "conf_parse",
    "conf_keys",
    "link_address", "link_not_in_cidr", "link_address_changed", "link_keys_fixed", "link_endpoint",
    "link_keepalive", "link_allowed_ips", "uplink_key", "uplink_conf", "rekey_conf", "section_form",
    "watch_value",       # значение раздела `watch` не того вида или (при записи на шлюзе) вне пределов ключа; `k` — ключ
    # применение на шлюзе (правило — gw.cfg; перечень закрыт здесь, чтобы сервер знал все коды)
    "busy",              # юнит обвязки ещё работает — с `retry`: сервер повторит
    "write",             # файл на шлюзе не записан (нет места, диск только для чтения)
    "link_down",         # линк на новом конфиге не поднялся (нет рукопожатия, скрипт отверг); вернулся ли прежний —
                         # `cfg_ack.unreverted` (`n` — срок пробы, с)
    "uplink_down",       # аплинк не поднялся за срок (`n` — срок, с); вернулся ли прежний — `cfg_ack.unreverted`;
                         # прежний не вернулся и шлюз назвал почему — `k`, `d` об откате, `n` — по-прежнему проба нового
    "bot_refused",       # мессенджер не принял токен
    "unit",              # юнит обвязки не переписан или не перевыставлен
    "host",              # служба хоста шлюза отказала (текст — в `d`)
    "unknown",
]
ListsWhy = Literal["off", "damaged", "write", "host", "unknown"]         # VPN-транзит выключен / фиды повреждены / …
OwnWhy = Literal["off", "write", "host", "no_helper", "unknown"]
SvcWhy = Literal["off", "write", "host", "form", "unknown"]             # form — запись не по форме (core.dns.model.shaped)
RekeyWhy = Literal["busy", "conf", "link_down", "declined", "host", "unknown"]   # busy — идёт другая смена ключей
# коды отказа ступени обновления шлюза (перечень — `gw.upd`). `busy` — идёт другое обновление или установка:
# другая команда сервера (`k` — её цель) либо установщик занят (`k` пусто); `rekey` — идёт смена ключей линка.
# `k` — установленный выпуск (`older`: цель старше — обновление только вперёд), линия цели (`line`: цель другой
# линии выпусков, чем у сервера — отказ `updates.gate`), пропущенный выпуск (`barrier`), минимум, с которого цель
# ставится (`no_step`); `n` — поколение AmneziaWG выпуска (`generation`). Кода «нужен сервер новее» нет: внутри
# линии выпуски совместимы, несовместимость — другая линия
UpdWhy = Literal["busy", "rekey", "signature", "fetch", "install", "host", "version", "older", "line", "not_release",
                 "no_release", "meta", "barrier", "digest", "generation", "no_step", "not_applied", "revert",
                 "silent", "unknown"]
RstWhy = Literal["big", "empty", "marks", "broken", "damaged", "superseded", "small", "closed", "rate", "unreadable",
                 "unknown"]                       # первые пять — relay.RelayWhy; прочие — правило backups

# семейство → коды (из Literal выше) — для parse_reason и эталона; отказ домену своего списка — ownlists.RejectWhy
CODES: Final[Mapping[ReasonFamily, tuple[str, ...]]] = {
    "cfg": get_args(CfgWhy), "lists": get_args(ListsWhy), "own": get_args(OwnWhy), "svc": get_args(SvcWhy),
    "rekey": get_args(RekeyWhy), "upd": get_args(UpdWhy), "rst": get_args(RstWhy)}
REJECT_CODES: Final[tuple[str, ...]] = get_args(RejectWhy)


@dataclass(frozen=True)
class Reason:
    """`c` — код семейства; `k` — о чём код (ключ раздела, подсеть, адрес; ≤ `K_MAX`, пусто — нет) — данные к
    словам, не текст; `n` — число при коде (срок, предел; 0 — нет); `d` — текст системы как есть (обрезан до
    `D_MAX`; пусто — нет)."""
    c: str
    k: str = ""
    n: int = 0
    d: str = ""


def pack_reason(family: ReasonFamily, r: Reason) -> dict[str, Json]:
    """`{"c": …}` и `k`, `n`, `d`, если не пусты; код вне перечня семейства — `ValueError` (ошибка отправителя)."""
    if r.c not in CODES[family]:
        raise ValueError(r.c)
    out: dict[str, Json] = {"c": r.c}
    if r.k:
        out["k"] = _line(r.k, K_MAX)
    if r.n:
        out["n"] = int(r.n)
    if r.d:
        out["d"] = _line(r.d, D_MAX)
    return out


def parse_reason(family: ReasonFamily, raw: Json) -> Reason:
    """Принятая причина; код вне перечня семейства — `Reason("unknown", d=<что прислали, обрезано>)`. Не
    словарь — `Reason("unknown")`."""
    if not isinstance(raw, dict):
        return Reason(UNKNOWN)
    c, k, n, d = raw.get("c"), raw.get("k"), raw.get("n"), raw.get("d")
    text = _line(d, D_MAX) if isinstance(d, str) else ""
    if not isinstance(c, str) or c not in CODES[family]:
        sent = _line(c, D_MAX) if isinstance(c, str) else ""
        return Reason(UNKNOWN, d=_line(" ".join(x for x in (sent, text) if x), D_MAX))
    num = n if isinstance(n, int) and not isinstance(n, bool) and 0 <= n < 2 ** 31 else 0
    return Reason(c, k=_line(k, K_MAX) if isinstance(k, str) else "", n=num, d=text)


def _line(text: str, limit: int) -> str:
    """Чужой текст — одной строкой без управляющих знаков, не длиннее `limit`."""
    return " ".join("".join(ch if ch.isprintable() else " " for ch in text).split())[:limit]

