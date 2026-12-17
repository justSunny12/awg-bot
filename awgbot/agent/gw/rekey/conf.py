"""conf.py — конфиг перехода ключей линка: сборка из стоящего и нового, отпечаток, закрытый ключ.

Конфиг перехода — стоящий сейчас (Endpoint, AllowedIPs, keepalive — как их держит документ на этот момент) с
ключами, PSK и обфускацией нового: `[Interface]` — из нового целиком (`Address` проверка сверила), в `[Peer]` — новые
`PublicKey` и `PresharedKey`. Между приглашением и переключением документ мог поменять Endpoint или подсети соседей —
переключение их не откатывает. Смена ключей после кода сопряжения (`peer_from_new`): стоящий конфиг — по токену
(`AllowedIPs` — только /30 линка, документа ещё не было), и `[Peer]` берётся из нового целиком — его собрал сервер со
всеми записями.
"""
from __future__ import annotations

from awgbot.agent.wire.gwchan.doc import LINK_CONTRACT
from awgbot.agent.wire.gwchan.prints import key_fp
from awgbot.agent.wire.gwchan.wgconf import Parsed, WgConfError, parse, render
from awgbot.agent.wire.keys import pubkey_of


def merge(standing_text: str, new: Parsed, *, peer_from_new: bool = False) -> Parsed:
    """Конфиг для переключения (см. шапку). Стоящий не разбирается — `WgConfError`."""
    standing = parse(standing_text)
    out = Parsed(stamp=new.stamp or standing.stamp)
    out.sections.append(("Interface", list(new.section("Interface"))))
    if peer_from_new:
        out.sections.append(("Peer", list(new.section("Peer"))))
        return out
    peer = [(k, v) for k, v in standing.section("Peer") if k.lower() not in ("publickey", "presharedkey")]
    peer = [("PublicKey", new.get("Peer", "PublicKey"))] + peer
    if new.get("Peer", "PresharedKey"):
        peer.insert(1, ("PresharedKey", new.get("Peer", "PresharedKey")))
    out.sections.append(("Peer", peer))
    return out


def text(conf: Parsed) -> str:
    """Разобранный конфиг линка — текстом со штампом контракта линка."""
    return render(conf, "link", stamp=conf.stamp or LINK_CONTRACT)


def key_print(conf: Parsed) -> str:
    """Отпечаток пары новых ключей для сверки глазами («ab12 cd34»); ключ не разобрать — пусто."""
    try:
        own = pubkey_of(conf.get("Interface", "PrivateKey"))
    except ValueError:
        return ""
    return key_fp(own, conf.get("Peer", "PublicKey"))


def priv_of(conf_text: str) -> str:
    """Закрытый ключ `[Interface]` текста конфига; не разобрать или нет — пусто."""
    try:
        return parse(conf_text).get("Interface", "PrivateKey").strip()
    except WgConfError:
        return ""


__all__ = ["key_print", "merge", "priv_of", "text"]
