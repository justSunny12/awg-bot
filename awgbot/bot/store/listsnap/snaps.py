"""snaps.py — часть пакета listsnap: снимки и отметки (таблица `list_snap`).

Запись (`keep`): тело v2 с `exp` и `msg` = 0; перед записью — уборка
своего чата (`_sweep`: протухшие — в отметки, живых не больше PER_CHAT − 1,
вытесняется самый ранний по `seq`; отметок — не больше TOMBS_PER_CHAT, старые
прочь). Разбираются только записи этого чата: снимки чужих чатов — до сотен по
десяткам килобайт — на каждую запись не читаются; их протухшие сжимает такт
после полуночи и чтение по ссылке. Пределы MAX_ROWS и MAX_BYTES: сверх — последняя
строка «… и ещё N — …», отрезанное целиком уходит в журнал порциями по
LOG_TAIL_ROWS строк (строка — до LOG_ROW_CHARS знаков), каждая строка журнала —
с ключом снимка и чатом. Когда источник сам отдал не все (`missing`), в
журнале их нет, и хвост говорит это («… и ещё N — в снимок не вошли»);
обрезало и хранилище — обе части. Текст вызывающего (`tail_note`) заменяет оба
варианта. N в шапке — настоящее число элементов (`n`). Одна строка больше
MAX_BYTES — снимок не пишется (сбой записи, хвост у вызывающего остаётся
текстом).

Чтение (`get`): протухший — по `exp` (экран и такт говорят одно и то
же), чужой чат — как несуществующий. Такт (`expire_due`): снимки с
наступившим сроком — в отметки, старые отметки — прочь; возвращает, чьи
сообщения теперь к правке."""
from __future__ import annotations

import json
import logging

from awgbot.render import timeutil

from .._db import COUNTERS, Files
from . import expiry

log = logging.getLogger("awgbot.db")


def _pkg():
    from awgbot.bot.store import listsnap
    return listsnap


def _chat(data: dict) -> int:
    try:
        return int(data.get("chat") or 0)
    except (TypeError, ValueError):
        return 0


def snaps(f: Files, chat: int | None = None) -> list[tuple[str, dict]]:
    """Снимки и отметки (записи сообщений — в своей таблице); chat — только этого
    чата: отбор в SQL по колонке чата, проверка — после разбора тела."""
    where, args = ("WHERE chat = ?", (int(chat),)) if chat is not None else ("", ())
    with f.read() as c:
        rows = c.execute(f"SELECT key, body FROM list_snap {where} ORDER BY rowid", args).fetchall()
    out = []
    for key, raw in rows:
        try:
            data = json.loads(raw or "{}")
        except ValueError:
            data = {}
        data = data if isinstance(data, dict) else {}
        if chat is not None and _chat(data) != int(chat):
            continue
        out.append((str(key), data))
    return out


def _age(data: dict) -> float:
    try:
        return timeutil.elapsed(timeutil.parse_iso(str(data.get("at") or "")))
    except ValueError:
        return float("inf")


def _tomb(data: dict, why: str = "") -> str:
    """Отметка на месте снимка: why — "" (срок вышел) или "evicted" (вытеснен
    новыми снимками чата) — экран называет причину."""
    return json.dumps({"chat": int(data.get("chat") or 0), "at": str(data.get("at") or ""), "gone": 1,
                       "why": why})


def _sweep(f: Files, found: list[tuple[str, dict]], chat: int) -> None:
    """По записям found (у записи — только чата chat): протухшие — в отметки;
    живых в чате — не больше PER_CHAT − 1 (место под новый, вытесняется самый
    ранний), отметок — не больше TOMBS_PER_CHAT; старые отметки — прочь."""
    p = _pkg()
    now = timeutil.now()
    tomb, drop = [], []
    live_mine, tombs_mine = [], []
    for k, d in found:
        if d.get("gone"):
            if _age(d) > p.TOMB_TTL_S:
                drop.append(k)
            elif int(d.get("chat") or 0) == int(chat):
                tombs_mine.append((str(d.get("at") or ""), k))
            continue
        if expiry.is_due(d, now):
            tomb.append((k, d, ""))
        elif int(d.get("chat") or 0) == int(chat):
            live_mine.append((int(d.get("seq") or 0), k, d))
    live_mine.sort(key=lambda x: x[0])
    while len(live_mine) > p.PER_CHAT - 1:
        _s, k, d = live_mine.pop(0)
        tomb.append((k, d, "evicted"))
    new_tombs = sum(1 for _k, d, _w in tomb if int(d.get("chat") or 0) == int(chat))
    tombs_mine.sort()
    while tombs_mine and len(tombs_mine) + new_tombs > p.TOMBS_PER_CHAT:
        drop.append(tombs_mine.pop(0)[1])
    apply(f, tomb, drop)


def apply(f: Files, tomb: list[tuple[str, dict, str]], drop: list[str]) -> None:
    if tomb or drop:
        with f.tx(COUNTERS) as c:
            c.executemany("UPDATE list_snap SET body = ?, chat = ? WHERE key = ?",
                          [(_tomb(d, why), _chat(d), k) for k, d, why in tomb])
            c.executemany("DELETE FROM list_snap WHERE key = ?", [(k,) for k in drop])


def keep(f: Files, chat, role, title, rows, back, new, n, missing, tail_note) -> str:
    """Тело записи снимка (вызывающий — Store.list_snap_keep: сбой — строка журнала и пусто)."""
    p = _pkg()
    rows = [str(r) for r in rows]
    found = snaps(f, int(chat))                          # только свой чат: seq — порядок вытеснения в чате
    seq = max((int(d.get("seq") or 0) for _k, d in found), default=0) + 1
    at = timeutil.now_iso()
    body = {"v": 2, "chat": int(chat), "role": str(role), "at": at, "exp": expiry.exp_iso(at), "seq": seq,
            "title": str(title), "n": int(n if n is not None else len(rows)), "rows": rows,
            "back": str(back or ""), "new": bool(new), "msg": 0}
    total = len(rows) + missing                          # источник мог отдать не все
    kept = min(len(rows), p.MAX_ROWS)
    if kept < total and kept == p.MAX_ROWS:
        kept -= 1                                         # место под строку «и ещё N»
    # отрезанное здесь целиком уйдёт в журнал; чего источник не дал, в журнале нет
    note = tail_note or (p.TAIL_IN_LOG if not missing else p.TAIL_LEFT_OUT)
    while True:
        if not tail_note and missing and kept < len(rows):
            # обрезали и здесь: часть хвоста в журнале есть, часть источник не дал
            note = f"{missing} {p.TAIL_LEFT_OUT}, остальные — в журнале бота"
        tail = [f"… и ещё {total - kept} — {note}"] if kept < total else []
        body["rows"] = rows[:kept] + tail
        raw = json.dumps(body, ensure_ascii=False)
        if len(raw.encode()) <= p.MAX_BYTES:
            break
        if kept <= 1:
            raise ValueError(f"одна строка не влезает в {p.MAX_BYTES // 1024} КБ")
        kept = max(1, kept - max(1, kept // 10))          # не влезло по объёму — короче на десятую
    _sweep(f, found, int(chat))
    key = p.new_key()
    while _has(f, key):
        key = p.new_key()                                 # занят — снимком или отметкой любого чата
    if kept < len(rows):
        # ключ выбран до строк журнала: по нему снимок сопоставим со ссылкой, когда
        # заголовки одинаковые (две рассылки, два итога «🗺 Подсети»)
        log.info("lists: «%s» (снимок %s, чат %d) — %d строк, в снимок вошли %d, остальные — ниже",
                 title, key, int(chat), len(rows), kept)
        for start in range(kept, len(rows), p.LOG_TAIL_ROWS):
            cut = [r[:p.LOG_ROW_CHARS] for r in rows[start:start + p.LOG_TAIL_ROWS]]
            log.info("lists: снимок %s — не вошли (строки %d–%d из %d): %s", key, start + 1,
                     start + len(cut), len(rows), cut)
    with f.tx(COUNTERS) as c:
        c.execute("INSERT INTO list_snap (key, chat, body) VALUES (?, ?, ?)", (key, int(chat), raw))
    return key


def _has(f: Files, key: str) -> bool:
    with f.read() as c:
        return c.execute("SELECT 1 FROM list_snap WHERE key = ?", (str(key),)).fetchone() is not None


def raw(f: Files, key: str) -> dict | None:
    """Тело снимка или отметки по ключу; нет или нечитаемо — None."""
    with f.read() as c:
        row = c.execute("SELECT body FROM list_snap WHERE key = ?", (str(key),)).fetchone()
    if row is None:
        return None
    try:
        data = json.loads(row[0] or "{}")
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def get(f: Files, key: str, chat: int) -> dict | None:
    """Снимок по ключу из этого чата; протухший или вытеснённый —
    {"stale": True, "at": …, "why": ""|"evicted"}; нет или чужой — None (и
    строка журнала: по экрану «больше нет» причину не разобрать)."""
    if ":" in str(key):
        log.info("lists: ключ %s — не снимок (чат %d)", key, int(chat))
        return None
    data = raw(f, key)
    if data is None:
        row = _has(f, key)
        log.info("lists: снимок %s %s (чат %d)", key, "— запись не читается" if row else "не найден", int(chat))
        return None
    if int(data.get("chat") or 0) != int(chat):
        log.info("lists: снимок %s — из другого чата, открывал %d", key, int(chat))
        return None                                      # чужой чат — как несуществующий
    if data.get("gone"):
        return {"stale": True, "at": str(data.get("at") or ""), "why": str(data.get("why") or "")}
    if expiry.is_due(data):
        apply(f, [(str(key), data, "")], [])
        return {"stale": True, "at": str(data.get("at") or ""), "why": ""}
    return data


def expire_due(f: Files, now=None) -> list[tuple[str, int]]:
    """Такт после полуночи: снимки с наступившим сроком — в отметки (любой чат),
    отметки старше TOMB_TTL_S — прочь. Возвращает (ключ, чат) сжатых снимков —
    их сообщения теперь к правке."""
    p = _pkg()
    now = now or timeutil.now()
    tomb, drop = [], []
    for k, d in snaps(f):
        if d.get("gone"):
            if _age(d) > p.TOMB_TTL_S:
                drop.append(k)
        elif expiry.is_due(d, now):
            tomb.append((k, d, ""))
    apply(f, tomb, drop)
    return [(k, int(d.get("chat") or 0)) for k, d, _w in tomb]


def bind(f: Files, key: str, chat: int, mid: int) -> bool:
    """Привязать снимок к сообщению: только свой чат, живой и ещё не показанный.
    True — привязан."""
    data = raw(f, key)
    if (not data or data.get("gone") or int(data.get("chat") or 0) != int(chat)
            or int(data.get("msg") or 0) not in (0, int(mid)) or expiry.is_due(data)):
        return False
    if int(data.get("msg") or 0) == int(mid):
        return True                                   # уже этого сообщения (запись терялась)
    data["msg"] = int(mid)
    with f.tx(COUNTERS) as c:
        c.execute("UPDATE list_snap SET body = ? WHERE key = ?", (json.dumps(data, ensure_ascii=False), str(key)))
    return True


def release(f: Files, key: str, mid: int) -> None:
    """Отпустить снимок (ссылки в сообщении больше нет): msg = 0, снимок живёт до срока."""
    data = raw(f, key)
    if not data or data.get("gone") or int(data.get("msg") or 0) != int(mid):
        return
    data["msg"] = 0
    with f.tx(COUNTERS) as c:
        c.execute("UPDATE list_snap SET body = ? WHERE key = ?", (json.dumps(data, ensure_ascii=False), str(key)))


def dead(f: Files, key: str, now=None) -> bool:
    """Ключ записи мёртв: снимка нет, он отметка или срок наступил."""
    data = raw(f, key)
    return not data or bool(data.get("gone")) or expiry.is_due(data, now)
