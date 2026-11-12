"""_uplink.py — конфиг аплинка с сервера AWG: сравнение со стоящим, ключи признания,
наблюдение «аплинк мёртв», решение.

Аплинк — единственная дорога агента в Telegram, поэтому новый конфиг
ставится только с согласия человека в чате (приглашение с отпечатком).
Молча — только ключи признания, если стоящий аплинк ими по-прежнему
признаётся, и аварийно — если агент сам 10 минут подряд видит аплинк
без хендшейка, а приехавший конфиг сервер назвал конфигом этого шлюза:
подтвердить в чате тогда нечем. Аварийное правило проверяется и при
приходе документа, и на каждом тике, пока вопрос висит: событие, уронившее
аплинк (финал переезда), обычно и рождает документ — секунды спустя,
когда «10 минут» ещё не набежали. Транзакция — `_uplinktxn`.
"""
from __future__ import annotations

import time
from typing import TYPE_CHECKING, Final

from awgbot.agent.gw._kit import Rec
from awgbot.agent.gw.cfg import _decide
from awgbot.agent.kernel.keys import pubkey_or_empty
from awgbot.common import wgconf
from awgbot.common.gwchan import gwcfg

if TYPE_CHECKING:
    from awgbot.agent.gw.cfg.ops import Cfg

UPLINK_ALIVE_SECONDS: Final = 180      # хендшейк моложе — аплинк жив (keepalive 25-35 с, рукопожатие раз в 2 мин)
UPLINK_DEAD_SECONDS: Final = 600       # аварийное правило: столько подряд агент сам видит аплинк без хендшейка
_POLICY_KEYS: Final = ("PostUp", "PostDown")   # дописывает скрипт обвязки, в сравнение не идут


def uplink_print(c: "Cfg", cached: bool = False) -> str:
    """Отпечаток стоящего аплинка: конфиг без строк политики и ключи
    признания из юнита. Аплинка нет — пусто. cached — для снимка, без команд."""
    s = c.p.svc
    text = s.uplink_text(cached)
    if not text:
        return ""
    pub, prev = s.uplink_keys()
    return gwcfg.uplink_print(text, pub, prev)


def device_pub(text: str) -> str:
    try:
        return pubkey_or_empty(wgconf.parse(text).get("Interface", "PrivateKey"))
    except wgconf.WgConfError:
        return ""


def fp(value: Rec) -> str:
    """Отпечаток пары ключей нового аплинка — устройство и сервер: тот же
    показывает карточка слота на ВПС."""
    try:
        conf = wgconf.parse(value.get("conf", ""))
    except wgconf.WgConfError:
        return ""
    return gwcfg.key_fp(pubkey_or_empty(conf.get("Interface", "PrivateKey")), conf.get("Peer", "PublicKey"))


def _canon(text: str) -> str:
    try:
        return wgconf.canonical(wgconf.drop_keys(wgconf.parse(text), _POLICY_KEYS), "uplink")
    except wgconf.WgConfError:
        return ""


# ── «аплинк мёртв» — только по наблюдению ────────────────────────────────────

def observe(c: "Cfg") -> bool:
    """Замер и ответ «мёртв ли аплинк». Мёртв — агент сам, по монотонным
    часам, видит его без свежего хендшейка UPLINK_DEAD_SECONDS подряд
    (интерфейса нет, пир не отвечал ни разу или хендшейк старше
    UPLINK_ALIVE_SECONDS). Сбой `awg show` — «не знаю»: окно не начинает и
    не обрывает. Перезапуск агента начинает наблюдение заново."""
    up = c.uplink
    iface = c.p.svc.uplink_if()
    state, age = c.p.guard.handshake_state(iface) if iface else ("absent", None)
    now = time.monotonic()
    since = up.dead_since
    if state == "ok" and age is not None and age <= UPLINK_ALIVE_SECONDS:
        up.dead_since = None
        return False
    if state == "unknown":
        return since is not None and now - since >= UPLINK_DEAD_SECONDS
    if since is None:
        up.dead_since = since = now
    return now - since >= UPLINK_DEAD_SECONDS


# ── решение ──────────────────────────────────────────────────────────────────

def decide(c: "Cfg", value: Rec) -> tuple[str, str]:
    """Что делать с разделом uplink: same — то же; keys — отличаются только
    ключи признания, а стоящий аплинк ими признаётся (молча); declined —
    от этого серверного значения уже отказались; emergency — аплинк мёртв
    по наблюдению (без вопроса); fresh — аплинка нет вовсе, а шлюз
    подключён командой (код подтверждён): вопрос задать негде, чата ещё
    нет (без вопроса); ask — приглашение человеку. И отпечаток
    серверного значения. Ключ устройства в конфиге проверка документа уже
    сверила с pubkey слота: сервер называет его конфигом этого шлюза."""
    s = c.p.svc
    server = gwcfg.uplink_print(value.get("conf", ""), value.get("pubkey", ""), value.get("prev_pubkey", ""))
    standing = s.uplink_text()
    if standing and gwcfg.uplink_print(standing, *s.uplink_keys()) == server:
        return "same", server
    new_canon = _canon(value.get("conf", ""))
    if standing and _canon(standing) == new_canon:
        mine = device_pub(standing)
        if mine and mine in (value.get("pubkey"), value.get("prev_pubkey")):
            return "keys", server
    if _decide.keep(c).get("uplink") == server:
        return "declined", server
    if not standing and s.fresh_uplink():
        return "fresh", server
    new_pub = device_pub(value.get("conf", ""))
    if new_pub and new_pub in (value.get("pubkey"), value.get("prev_pubkey")) and observe(c):
        return "emergency", server
    return "ask", server


def same_device(c: "Cfg", value: Rec) -> bool:
    """Ключ устройства в новом конфиге — тот же, что у стоящего аплинка."""
    mine = device_pub(c.p.svc.uplink_text())
    return bool(mine) and mine == device_pub(value.get("conf", ""))
