"""check_conf.py — проверка формы конфигов в документе: линк, аплинк, смена ключей линка, разделы резерва,
документ целиком.

Белый список ключей по видам конфига — у службы хоста (`core.link.model.conf_check`), его зовут и здесь, чтобы
отказ был до отправки. Правило «какими должны быть `AllowedIPs`» сторона передаёт аргументом (`AllowedCheck`):
сервер собирает желаемое (`slots/cfg`), шлюз проверяет принятое (`gw/cfg`).
"""
from __future__ import annotations

from typing import Callable, Mapping, Sequence

from awgbot.agent.wire.gwchan.doc import Doc, EnvPut, LinkConf, QuorumSection, ReserveSection, UplinkConf
from awgbot.agent.wire.gwchan.reasons import CfgWhy
from awgbot.agent.wire.gwchan.wgconf import Parsed

# правило AllowedIPs стороны: записи [Peer] → код отказа (`link_allowed_ips`) или None
AllowedCheck = Callable[[Sequence[str]], CfgWhy | None]


def check_link(conf: LinkConf, env: EnvPut, *, link_cidr: str, address: str = "",
               fixed: Mapping[str, str] | None = None, allowed: AllowedCheck | None = None) -> Parsed:
    """Конфиг линка: белый список вида `link`, ровно один `[Peer]`, только штамп в комментариях, `Address` —
    тот же адрес в той же /30 (`address` — стоящий; пусто — при сопряжении), ключи, PSK и обфускация — те же,
    что стоят (`fixed`; меняются только сменой ключей), `Endpoint` — допустимый хост, keepalive — число или
    диапазон, `AllowedIPs` — правилом стороны."""
    ...


def check_uplink(up: UplinkConf) -> Parsed:
    """Конфиг аплинка: белый список вида `uplink`, `Table = off`, ключи признания — base64 от 32 байт."""
    ...


def check_link_rekey(conf_text: str, standing_text: str) -> Parsed:
    """Конфиг линка при смене ключей: белый список, только штамп, `Address` тот же, что стоит; новые ключи
    сходятся (открытый ключ выводится из закрытого — `wire.keys.pubkey_of`)."""
    ...


def check_reserve(raw: object) -> ReserveSection:
    """Раздел `reserve`: конфиг линка к резерву (белый список `rsvlink`, `Table = off`), поля по форме."""
    ...


def check_quorum(raw: object) -> QuorumSection:
    """Раздел `quorum`: линия a|b, поколение и порог, состав узлами (≤ 64), порт ответчика, точка ключа
    кворума (2…254, 16 байт hex)."""
    ...


def check_doc(doc: Doc, *, link_cidr: str, address: str = "", fixed: Mapping[str, str] | None = None,
              allowed: AllowedCheck | None = None) -> Doc:
    """Документ целиком до первого действия: раздел `env` обязателен, прочие — какие приехали; не прошёл один —
    `check.CfgRefused` (на шлюзе ничего не тронуто). Ответ — документ с проверенными значениями."""
    ...
