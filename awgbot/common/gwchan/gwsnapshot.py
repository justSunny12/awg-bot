"""
gwsnapshot.py — снимок состояния шлюза для канала.

Снимок НЕ описывает машину в локальной сети. Он отвечает на четыре вопроса, которые
задаёт сам ВПС и на которые сегодня отвечает догадкой:

  1. то ли стоит на шлюзе, что я выдал в конфигурации;
  2. это мой шлюз и что на нём за код;
  3. сработало ли то, что я включил кнопкой на ВПС;
  4. ждёт ли на шлюзе что-то человека, когда шлюзу некуда ему написать, и сколько
     (`attn` — одно число без содержания, только у шлюза без своего канала и только
     в новой форме; со своим каналом поля нет вовсе).

К первому вопросу — и поле `srv_ep` новой формы: адрес, по которому шлюз на деле достучался
до сервера (адрес пира линка в ядре при свежем рукопожатии). Сервер своего публичного адреса
после его смены не знает — знает записанный; по факту шлюза он кладёт в документ этого слота
тот адрес, на котором линк жив. Линк не свежий — поля нет.

Всё, что не отвечает ни на один из четырёх, сюда не входит — даже если его легко
взять и оно красиво выглядит на экране. Вердикты, по которым решение принимает
сам агент (железо, монитор здоровья, SSH, локальная сеть, маршруты к Telegram),
остаются в его чате: второй источник правды о том же факте всегда отстаёт, и
человек будет чинить по устаревшей картинке.

Отдельный модуль, а не поле в GwStatus: GwStatus растёт по своим причинам (он
рисует панель агента), и общая структура рано или поздно протащила бы в канал
поле «раз уж оно тут есть». Границу сторожит тест на закрытый список имён.

Здесь — поля, чистка принятого, дельта и её наложение: их читают обе стороны.
Сборка снимка на шлюзе (`collect`, `boot_id`, `link_contract` — чтение хоста)
— в `awgbot/domain/gwsnapshot.py`.
"""
from __future__ import annotations

import re

# Закрытый список полей. Тест падает на появлении нового: без сторожа в снимок
# со временем натечёт всё, что «и так снимается».
FACT_FIELDS = ("bundle", "link_contract", "mark_status",
               "agent_version", "awg_generation", "agent_bot", "cfg")
# cfg — отпечатки разделов документа конфигурации, которые стоят на шлюзе
# (common/gwchan/gwcfg): по ним ВПС решает, что доставить; gen — поколение последнего
# применённого документа. Всё из локального: юнит, конфиги, БД агента.
# Поля блока bundle — те же ключи, что везёт бандл в юнит, одной таблицей в
# common/gwlink: разойдись списки, сверка на ВПС молча не видела бы расхождения.
from awgbot.common import gwlink as _gwlink  # noqa: E402
from awgbot.common import srvaddr as _srvaddr  # noqa: E402
BUNDLE_FIELDS = tuple(_gwlink.snap_field(k) for k in _gwlink.BUNDLE_KEYS)
# lan_addr — адрес шлюза в его локальной сети (интерфейс VPN-транзита): ВПС
# подставляет его в настройку роутера вместо плейсхолдера. Локальное чтение,
# как и всё остальное; агент без транзита шлёт пустую строку.
FIELDS = FACT_FIELDS + ("peer_nets", "egress_ok", "lan_addr", "rev", "ts", "boot_id", "rsv", "quo")
_LAN_ADDR_RE = re.compile(r"^\d{1,3}(\.\d{1,3}){3}$")

_USERNAME_RE = re.compile(r"[A-Za-z0-9_]{1,32}")   # username Telegram — и только он идёт в ссылку
_CFG_SECTIONS = ("env", "link", "uplink", "mail", "token", "server", "reserve", "quorum")   # = gwcfg.SECTIONS, сверяет тест

# Новая форма канала (шлюз назвал возможность `id1`): вместо имени одного бота
# `agent_bot` — перечень адаптеров `adapters` (пустой — бота нет), в отпечатках
# `cfg` — `bot` вместо `token` и `admin`. Перечни выше — прежняя форма, они
# заморожены: по ним сервер говорит со шлюзом прежнего выпуска.
# `attn` — четвёртый вопрос шапки: только в новой форме (прежний сервер его не знает).
# `srv_ep` — где шлюз достучался до сервера: тоже только в новой форме.
FACT_FIELDS_ID1 = tuple("adapters" if f == "agent_bot" else f for f in FACT_FIELDS)
FIELDS_ID1 = tuple("adapters" if f == "agent_bot" else f for f in FIELDS) + ("attn", "srv_ep")
ATTN_MAX = 999                                     # больше — не число шлюза, а мусор: поле отброшено
_CFG_SECTIONS_ID1 = ("bot", "admin")               # сверх прежних; приходят только в новой форме
_ADAPTERS_MAX = 4
_PROVIDER = "telegram"


def delta(prev: dict | None, cur: dict) -> dict:
    """Что изменилось между снимками. Пусто — значит по каналу не уходит
    ничего: это обычное состояние на дни, а не особый случай.

    `rev`, `ts` и `boot_id` в сравнение не идут: первые два меняются всегда,
    третий — только вместе с новой сессией, которая и так начинается с полного
    снимка.
    """
    if not prev:
        return {k: v for k, v in cur.items() if k not in ("rev", "ts")}
    out: dict = {}
    for key in cur:
        if key in ("rev", "ts", "boot_id"):
            continue
        if cur[key] != prev.get(key):
            out[key] = cur[key]
    # Исчезнувшее поле — тоже новость: функцию выключили, и вердикта больше нет.
    for key in prev:
        if key not in cur and key not in ("rev", "ts", "boot_id"):
            out[key] = None
    return out


_MAX_STR = 512
_MAX_LIST = 64


def _clean_str(val) -> str:
    return str(val)[:_MAX_STR] if isinstance(val, (str, int, float)) else ""


def sanitize(raw: dict) -> dict:
    """Привести принятое к известным полям и длинам.

    Снимок приходит СО ШЛЮЗА, а он может быть скомпрометирован: для ВПС это
    недоверенные данные для отрисовки, и ничего больше. Поэтому закрытый
    список полей, потолки длин, никакой интерпретации — лишнее отбрасывается
    молча, а не «на всякий случай сохраняется».
    """
    out: dict = {}
    src = raw if isinstance(raw, dict) else {}
    bundle = src.get("bundle")
    if isinstance(bundle, dict):
        out["bundle"] = {k: _clean_str(bundle.get(k, "")) for k in BUNDLE_FIELDS}
    for key in ("link_contract", "mark_status", "agent_version", "boot_id", "ts"):
        if key in src:
            out[key] = _clean_str(src[key])
    if "awg_generation" in src:
        try:
            out["awg_generation"] = int(src["awg_generation"])
        except (TypeError, ValueError):
            pass
    ab = src.get("agent_bot")
    if isinstance(ab, dict):
        # username уходит в адрес ссылки — только то, что Telegram и выдаёт
        username = _clean_str(ab.get("username", ""))
        out["agent_bot"] = {"username": username if _USERNAME_RE.fullmatch(username) else "",
                            "name": _clean_str(ab.get("name", ""))[:64]}
    ad = src.get("adapters")
    if isinstance(ad, list):
        out["adapters"] = _adapters(ad)
    if "attn" in src:
        # число без содержания: целое в пределе — как есть, исчезло (дельта) — None, прочее отброшено
        n = src["attn"]
        if n is None or (isinstance(n, int) and not isinstance(n, bool) and 0 <= n <= ATTN_MAX):
            out["attn"] = n
    if "srv_ep" in src:
        # адрес идёт в `Endpoint` документа слота: только одноадресный IPv4 как есть; исчез (дельта) —
        # None, прочее отброшено — как без поля
        ep = src["srv_ep"]
        if ep is None or _srvaddr.unicast(ep):
            out["srv_ep"] = None if ep is None else _srvaddr.unicast(ep)
    if "egress_ok" in src:
        val = src["egress_ok"]
        out["egress_ok"] = bool(val) if isinstance(val, bool) else None
    if "lan_addr" in src:
        # адрес уходит в команды для роутера: только IPv4 как есть, иначе пусто
        addr = _clean_str(src["lan_addr"]).strip()
        out["lan_addr"] = addr if _LAN_ADDR_RE.match(addr) else ""
    pn = src.get("peer_nets")
    if isinstance(pn, dict):
        missing = pn.get("missing")
        out["peer_nets"] = {
            "ok": bool(pn.get("ok")),
            "missing": [_clean_str(x) for x in list(missing)[:_MAX_LIST]]
            if isinstance(missing, list) else [],
        }
    elif "peer_nets" in src and src["peer_nets"] is None:
        out["peer_nets"] = None
    if "rev" in src:
        try:
            out["rev"] = int(src["rev"])
        except (TypeError, ValueError):
            pass
    cfg = src.get("cfg")
    if isinstance(cfg, dict):
        # отпечатки — только hex по 16 знаков, поколение — целое: экран и сверка
        # не получат ничего, кроме того, что сами умеют сравнивать
        try:
            gen = int(cfg.get("gen") or 0)
        except (TypeError, ValueError):
            gen = 0
        out["cfg"] = {"gen": gen, **{s: _gwlink.clean_hex(cfg.get(s), 16) for s in _CFG_SECTIONS},
                      **{s: _gwlink.clean_hex(cfg.get(s), 16) for s in _CFG_SECTIONS_ID1 if s in cfg}}
    elif "cfg" in src and src["cfg"] is None:
        out["cfg"] = None
    rsv = src.get("rsv")
    if isinstance(rsv, dict):
        # резерв глазами шлюза: связь с резервом, доля, пересылка — только строки
        # из перечня и целые; экран сервера и готовность направления читают это
        seen = _clean_str(rsv.get("seen", ""))
        out["rsv"] = {"seen": seen if seen in ("ok", "suspect", "down", "absent") else "",
                      "since": _clean_str(rsv.get("since", ""))[:40],
                      "gen": int(rsv.get("gen") or 0) if str(rsv.get("gen") or "0").isdigit() else 0,
                      "open": bool(rsv.get("open")), "state": _clean_str(rsv.get("state", ""))[:16],
                      "primary": _clean_str(rsv.get("primary", ""))[:16]}
    elif "rsv" in src and src["rsv"] is None:
        out["rsv"] = None
    quo = src.get("quo")
    if isinstance(quo, dict):
        # кворум глазами шлюза: взгляд на основу, поколение состава, известная эпоха
        w = _clean_str(quo.get("w", ""))
        out["quo"] = {"w": w if w in ("see", "sus", "uns", "new", "held") else "",
                      "since": _clean_str(quo.get("since", ""))[:40],
                      "g": int(quo.get("g") or 0) if str(quo.get("g") or "0").isdigit() else 0,
                      "e": int(quo.get("e") or 0) if str(quo.get("e") or "0").isdigit() else 0,
                      "q": int(quo.get("q") or 0) if str(quo.get("q") or "0").isdigit() else 0}
        qf = _print16(quo.get("qf"))                       # отпечаток многочлена точки; прежний агент — нет
        if qf:
            out["quo"]["qf"] = qf
        pg = quo.get("pg")
        if isinstance(pg, dict) and str(pg.get("q") or "0").isdigit() and int(pg.get("q") or 0):
            # точка отдана кандидату: какого многочлена и когда — сигнал основе о возможно известном ключе
            out["quo"]["pg"] = {"q": int(pg["q"]), "at": _clean_str(pg.get("at", ""))[:40]}
            if _print16(pg.get("qf")):
                out["quo"]["pg"]["qf"] = _print16(pg.get("qf"))
    elif "quo" in src and src["quo"] is None:
        out["quo"] = None
    return out


def _adapters(raw: list) -> list[dict]:
    """Перечень адаптеров шлюза — до известных полей: поставщик из перечня,
    короткое имя — только то, что Telegram и выдаёт (оно идёт в ссылку)."""
    out: list[dict] = []
    for item in raw[:_ADAPTERS_MAX]:
        if not isinstance(item, dict) or item.get("p") != _PROVIDER:
            continue
        handle = _clean_str(item.get("handle", ""))
        out.append({"p": _PROVIDER, "handle": handle if _USERNAME_RE.fullmatch(handle) else "",
                    "name": _clean_str(item.get("name", ""))[:64]})
    return out


def bot_of(snap: dict | None) -> dict | None:
    """Бот шлюза по снимку любой формы — `{"username", "name"}`. Новая форма
    называет адаптеры: бота среди них нет — `None`; прежняя — имя одного бота."""
    src = snap if isinstance(snap, dict) else {}
    ad = src.get("adapters")
    if isinstance(ad, list):
        for item in ad:
            if isinstance(item, dict) and item.get("p") == _PROVIDER:
                return {"username": str(item.get("handle") or ""), "name": str(item.get("name") or "")}
        return None
    ab = src.get("agent_bot")
    return ab if isinstance(ab, dict) else None


def without_bot(off: bool, caps, snap) -> bool:
    """У шлюза своего бота нет: так решил администратор (`off`) — или шлюз новой формы канала
    прислал снимок без бота. Решение записано, а шлюз на связи прежней формой (раздел «без
    бота» ему не дойдёт, его бот жив) — шлюз с ботом; возможности ещё неизвестны (не
    подключался) — действует решение. Шлюз новой формы, от которого снимка новой формы ещё не
    было, — с ботом: «нет данных» не «бота нет»."""
    from awgbot.common.gwchan import id1
    new_form = id1.CAP in set(caps or ())
    if off:
        return not list(caps or ()) or new_form
    if not new_form or not isinstance(snap, dict) or not isinstance(snap.get("adapters"), list):
        return False
    return bot_of(snap) is None


def _print16(v) -> str:
    """Отпечаток (rsvkeys.q_print): 16 знаков hex — он, иначе пусто."""
    s = str(v or "").lower() if isinstance(v, str) else ""
    return s if re.fullmatch(r"[0-9a-f]{16}", s) else ""


def apply_delta(snap: dict, patch: dict) -> dict:
    """Наложить дельту на хранимый снимок. None в значении — поле исчезло."""
    out = dict(snap or {})
    for key, val in (patch or {}).items():
        if key in ("rev", "ts", "seq", "t"):
            continue
        if val is None:
            out.pop(key, None)
        else:
            out[key] = val
    return out
