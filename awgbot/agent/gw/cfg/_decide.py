"""_decide.py — разделы с сервера, которые стоят и на шлюзе (почта, аплинк, администратор): молча
или вопрос, памятка «оставить своё».

Правило: стоящее — заглушка (ящик не задан, аплинка нет) или совпадает с
серверным — применяется молча; стоящее своё и отличается — вопрос человеку;
«оставить своё» запоминается по отпечатку серверного значения: тот же
отпечаток не спрашивается снова, новое — новый вопрос. Признака «своё / с
сервера» нет, и «сервер всегда прав» — тоже. У администратора (раздел `admin`
новой формы) заглушки нет: молча он не меняется никогда.
"""
from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Any, Final

from awgbot.agent.gw import _question
from awgbot.agent.gw._kit import Rec
from awgbot.agent.gw.cfg import _id1
from awgbot.common.gwchan import gwcfg, id1

if TYPE_CHECKING:
    from awgbot.agent.gw.cfg.ops import Cfg

# порядок очереди: аплинк (дорога агента в Telegram) — первым, затем почта и
# копия настроек шлюза с сервера (keep: живёт в своём состоянии, модуль keep);
# ключи линка стоят ещё раньше, но живут в своём состоянии перехода (rekey).
# Это очередь прежней формы; новая (`id1.QUESTION_SECTIONS`) ставит раздел
# `admin` вторым — от него зависит, кто отвечает на остальные вопросы в чате
QUESTION_SECTIONS: Final = ("uplink", "mail", "keep")

GWCFG_KEEP_KEY: Final = "gwcfg_keep"          # {раздел: отпечаток серверного значения, от которого отказались}
GWCFG_PENDING_KEY: Final = "gwcfg_pending"    # {раздел: серверное значение}, пока вопрос висит
GWCFG_WAIT_KEY: Final = "gwcfg_wait"          # {раздел: {"mine": отпечаток стоящего, "server": отпечаток, "gen", "hash"}}

# вопрос вешает поток канала (применение документа), снимает — поток экрана
# (ответ человека): оба читают и переписывают pending/wait целиком — под
# одним замком, иначе одна запись затирает другую
Q_LOCK: Final = threading.RLock()


def keep(c: "Cfg") -> Rec:
    return c.p.svc.cfg_json(GWCFG_KEEP_KEY)


def wait(c: "Cfg") -> Rec:
    return c.p.svc.cfg_json(GWCFG_WAIT_KEY)


def pending(c: "Cfg") -> Rec:
    data = c.p.svc.cfg_json(GWCFG_PENDING_KEY)
    if isinstance(data.get("uplink"), dict):
        data["uplink"] = c.p.svc.uplink_pending_fill(data["uplink"])   # конфиг аплинка — из файла
    return data


def section_prints(c: "Cfg", section: str, value: Any) -> tuple[str, str]:
    """(отпечаток стоящего, отпечаток серверного) для раздела."""
    if section == "mail":
        return c.mail_print(), gwcfg.mail_print(value)
    if section == "uplink":
        return c.p.svc.uplink_print(), gwcfg.uplink_print(value.get("conf", ""), value.get("pubkey", ""),
                                                          value.get("prev_pubkey", ""))
    if section == "admin":
        # описатель: значение — перечень привязок, а не словарь раздела
        return _id1.standing_print(c), id1.admin_print(value if isinstance(value, list) else [])
    return "", ""                                     # раздела в документе больше нет


def decide(c: "Cfg", section: str, value: Any) -> tuple[str, str]:
    """Что делать с разделом: ("apply" — молча, "same" — ничего, "ask" —
    вопрос, "declined" — отказались от этого же серверного значения),
    и отпечаток серверного значения. У раздела `admin` заглушки нет: пустое
    стоящее (привязок Telegram нет) — тоже вопрос."""
    mine, server = section_prints(c, section, value)
    if not mine and section != "admin":
        return "apply", server                       # заглушка: применяем молча
    if mine == server:
        return "same", server
    if keep(c).get(section) == server:
        return "declined", server
    return "ask", server


def hold(c: "Cfg", section: str, value: Any, server_print: str, gen: int, digest: str) -> None:
    """Вопрос повис: серверное значение — в pending, отпечатки — в wait; новое
    серверное значение заменяет прежний вопрос."""
    s = c.p.svc
    mine, _ = section_prints(c, section, value)
    with Q_LOCK:
        pend = s.cfg_json(GWCFG_PENDING_KEY)
        pend[section] = s.uplink_pending_put(value) if section == "uplink" else value
        w = wait(c)
        w[section] = {"mine": mine, "server": server_print, "gen": int(gen), "hash": digest}
        with c.p.db().transaction():                  # значение и отпечатки — одной записью
            s.cfg_json_set(GWCFG_PENDING_KEY, pend)
            s.cfg_json_set(GWCFG_WAIT_KEY, w)


def release(c: "Cfg", section: str) -> None:
    """Снять вопрос: pending и wait раздела стираются, событие о нём — тоже (тем же шагом: каждый
    путь, которым вопрос перестаёт висеть, — ответ, снятие ручной правкой, документ без раздела, —
    идёт сюда)."""
    s = c.p.svc
    with Q_LOCK:
        with c.p.db().transaction():
            for key in (GWCFG_PENDING_KEY, GWCFG_WAIT_KEY):
                data = s.cfg_json(key)
                if section in data:
                    del data[section]
                    s.cfg_json_set(key, data)
            _question.withdraw(c.events, section)
        if section == "uplink":
            s.uplink_pending_drop()


def question_stale(c: "Cfg", section: str) -> bool:
    """Стоящее поменяли руками, пока вопрос висел: отпечаток стоящего не тот,
    что был при вопросе — вопрос снимается без памятки."""
    w = wait(c).get(section)
    if not w:
        return False
    mine, _ = section_prints(c, section, pending(c).get(section) or {})
    return bool(mine != w.get("mine", ""))


def drop_stale_questions(c: "Cfg") -> list[str]:
    """Снять вопросы, потерявшие смысл; вернуть снятые разделы."""
    dropped = []
    for section in list(wait(c)):
        if question_stale(c, section):
            release(c, section)
            dropped.append(section)
    return dropped


# ── применение ───────────────────────────────────────────────────────────────

def apply_mail(c: "Cfg", mail: Rec) -> Rec:
    """Сохранить почту с сервера и проверить вход IMAP и SMTP. Проверка не
    прошла — почта всё равно сохранена, итог — в note."""
    s = c.p.svc
    s.email_save(mail["login"], mail["password"], mail["imap_host"], int(mail["imap_port"]),
                 mail["smtp_host"], int(mail["smtp_port"]))
    try:
        ok, why = s.email_check()
    except Exception as e:                           # noqa: BLE001 — таймаут IMAP, сеть
        ok, why = False, str(e)
    return {"state": "ok" if ok else "fail", "why": "" if ok else why}


def answer(c: "Cfg", section: str, accept: bool) -> Rec:
    """Ответ человека на вопрос: принять с сервера — применить отложенное
    значение (памятка стирается); оставить своё — памятка с серверным
    отпечатком. Возвращает {"ok", "section", "accepted", "note", "gen", "hash",
    "print"} — для ответа серверу и итога в чате; вопроса нет — ok False.
    Замок — только на записи (hold, release): само применение ходит
    в сеть (проверка почты, проба аплинка), держать под ним поток канала нельзя."""
    w = wait(c).get(section)
    value = pending(c).get(section)
    if not w or value is None:
        return {"ok": False, "section": section, "accepted": accept, "note": {}, "gen": 0, "hash": "", "print": ""}
    kept = keep(c)
    note: Any = {}
    if accept and section == "uplink":
        res = c.p.svc.uplink_apply(value)
        if res.get("state") == "busy":
            # обвязка занята прогоном юнита — ничего не тронуто, вопрос остаётся
            return {"ok": True, "section": section, "accepted": True, "busy": True,
                    "note": {"state": "busy", "why": res["error"]}, "gen": 0, "hash": "", "print": ""}
        release(c, section)                           # прежний на месте или новый стоит — вопрос отслужил
        if not res["ok"]:
            return {"ok": True, "section": section, "accepted": True,
                    "note": {"state": "fail", "why": res["error"], "how": res.get("state", ""),
                             "back_why": res.get("back_why", "")},
                    "failed": res["error"], "gen": int(w.get("gen") or 0), "hash": str(w.get("hash") or ""),
                    "print": w.get("server", "")}
        kept.pop(section, None)
        c.p.svc.cfg_json_set(GWCFG_KEEP_KEY, kept)
        return {"ok": True, "section": section, "accepted": True, "note": {"state": "ok"},
                "gen": int(w.get("gen") or 0), "hash": str(w.get("hash") or ""), "print": w.get("server", "")}
    if accept and section == "admin":
        got = _id1.accept(c, value)
        if not got["ok"]:
            # ничего не тронуто: вопрос остаётся, серверу — отказ с причиной
            return {"ok": True, "section": section, "accepted": True, "note": {"state": "fail", "why": got["why"]},
                    "failed": got["why"], "gen": int(w.get("gen") or 0), "hash": str(w.get("hash") or ""),
                    "print": w.get("server", "")}
        note = {"state": "ok"}
        kept.pop(section, None)
    elif accept:
        try:
            note = apply_mail(c, value)
        except (ValueError, OSError) as e:
            # не применилось (диск, значение): вопрос остаётся, серверу — отказ с причиной
            return {"ok": True, "section": section, "accepted": True, "note": {"state": "fail", "why": str(e)},
                    "failed": str(e), "gen": int(w.get("gen") or 0), "hash": str(w.get("hash") or ""),
                    "print": w.get("server", "")}
        kept.pop(section, None)
    else:
        kept[section] = w.get("server", "")
    c.p.svc.cfg_json_set(GWCFG_KEEP_KEY, kept)
    release(c, section)
    return {"ok": True, "section": section, "accepted": accept, "note": note,
            "gen": int(w.get("gen") or 0), "hash": str(w.get("hash") or ""), "print": w.get("server", "")}
