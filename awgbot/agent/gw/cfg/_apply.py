"""_apply.py — документ целиком: проверка до первого действия, разделы по порядку, ответ cfg_ack,
очередь ответа.

Сервер — источник желаемого, шлюз — источник фактов: агент сообщает в снимке
отпечатки стоящего, получает документ целиком, проверяет его до первого
действия и применяет по разделам; что применено, что ждёт человека, что
отклонено и что не применилось — в ответе.
"""
from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING, Any, Final, Iterable

from awgbot.agent.gw._kit import Rec, log
from awgbot.agent.gw.cfg import _decide
from awgbot.agent.gw.cfg._prints import GW_SERVER_NAME_KEY, GWCFG_GEN_KEY, GWCFG_HASH_KEY
from awgbot.common import wgconf
from awgbot.common.gwchan import gwcfg, id1
from awgbot.proto import events as ev
from awgbot.render.gateway import doc as _doc_words

if TYPE_CHECKING:
    from awgbot.agent.gw.cfg.ops import Cfg

GWCFG_ACK_PENDING_KEY: Final = "gwcfg_ack_pending"    # ответ, который не ушёл: линк перезапускался, сессия умерла


def apply_cfg(c: "Cfg", msg: Rec) -> Rec:
    """Применить документ с сервера. Возвращает {"ack": тело cfg_ack,
    "ask": [разделы с новыми вопросами], "changed", "restart"}; человеку —
    событие итога (что применено и что при этом случилось) или отказа проверки.

    Документ проверяется целиком до первого действия: одно значение не
    прошло — отвергается всё, шлюз не тронут. Порядок разделов: имя
    сервера; env + link одной транзакцией; почта; фраза — по правилу
    «молча или вопрос». Временный отказ транзакции (юнит обвязки ещё
    работает) — ответ с retry и без события: сервер повторит."""
    s = c.p.svc
    parsed = gwcfg.parse(msg)
    gen, digest = parsed["gen"], parsed["hash"]
    # форма канала: новая — разделы бота и администратора вместо токена; прежняя —
    # как прежде. Раздел не своей формы отбрасывается, как неизвестный
    form = c.form()
    own = "bot" if "bot" in form else "token"
    for name in (("token",) if own == "bot" else ("bot", "admin")):
        parsed["sections"].pop(name, None)
    try:
        checked = c.p.host.check_doc(parsed, link_cidr=s.link_cidr(), address=s.link_address(),
                                     fixed=s.link_fixed(), iface_nets=s.iface_nets())
    except gwcfg.CfgError as e:
        log.warning("gateway: документ конфигурации №%s не прошёл проверку: %s", gen, e)
        c.events.emit(ev.evt_gateway_cfg_rejected, "", {"reason": str(e)})
        return {"ack": gwcfg.ack_build(gen, digest, failed={"*": str(e)}, names=form), "ask": []}
    applied: list[str] = []
    changed: list[str] = []
    wait: Rec = {}
    declined: Rec = {}
    failed: Rec = {}
    notes: list[str] = []
    asks: list[str] = []
    db = c.p.db()
    # 1. имя сервера — в БД агента
    if "server" in checked:
        if (db.get_state(GW_SERVER_NAME_KEY) or "") != checked["server"]["name"]:
            db.set_state(GW_SERVER_NAME_KEY, checked["server"]["name"])
            changed.append("server")
        applied.append("server")
    # 2. env + link — одна транзакция
    link_conf = checked.get("link")
    link_text = None
    if link_conf is not None:
        link_text = wgconf.render(link_conf, "link", stamp=link_conf.stamp or "1")
    res = s.apply_env_link(checked["env"], link_text)
    if res.get("retry"):
        return {"ack": gwcfg.ack_build(gen, digest, retry=True, failed={"env": res["error"]}, names=form),
                "ask": []}
    if res["ok"]:
        applied.append("env")
        if link_conf is not None:
            applied.append("link")
        changed += res["changed"]
    else:
        failed["env"] = res["error"]
        if link_conf is not None:
            failed["link"] = res["error"]
        notes.append(_doc_words.env_failed(res["changed"], res["error"]))
    # 3. почта — молча или вопрос
    if "mail" not in checked:
        _decide.release(c, "mail")                    # раздела у сервера больше нет — вопрос потерял смысл
    else:
        value = checked["mail"]
        verdict, server_print = _decide.decide(c, "mail", value)
        if verdict != "ask":
            _decide.release(c, "mail")                # совпало, применяется молча или отклонено ранее
        if verdict == "apply":
            try:
                note = _decide.apply_mail(c, value)
            except (ValueError, OSError) as e:
                failed["mail"] = str(e)
            else:
                applied.append("mail")
                changed.append("mail")
                notes += mail_lines(c, note)
        elif verdict == "same":
            applied.append("mail")
        elif verdict == "declined":
            declined["mail"] = server_print
        else:
            held = _decide.wait(c).get("mail")
            _decide.hold(c, "mail", value, server_print, gen, digest)
            wait["mail"] = server_print
            if not held or held.get("server") != server_print:
                asks.append("mail")
    # 4. администратор (новая форма) — только вопросом: раньше бота, чтобы новый
    # бот поднимался уже при принятых привязках
    _admin(c, checked, gen, digest, applied, wait, declined, asks)
    retry = False
    # 5. бот шлюза (раздел bot новой формы, token прежней — тем же путём) — только
    # тот же бот; перезапуск агента — после ответа серверу (клиент канала), иначе
    # ответ ушёл бы в никуда. Шлюз, подключённый командой, без аплинка: getMe
    # нового токена идёт через аплинк — токен после аплинка
    restart = False
    token_late = s.fresh_uplink() and "uplink" in checked and not s.uplink_text()
    bot = id1.bot_from_token(checked["token"]) if "token" in checked else checked.get("bot")

    def _token() -> bool:
        nonlocal retry
        res = c.bot_apply(bot or {})
        if res["state"] == "same":
            applied.append(own)
        elif res["state"] == "applied":
            applied.append(own)
            changed.append(own)
            return True
        else:
            failed[own] = res["error"]
            retry = retry or res["state"] == "retry"
            if res["state"] == "failed":
                # бот на прежнем токене может быть жив (токен другого бота) — сказать
                notes.append(_doc_words.token_failed(res["error"]))
        return False

    if bot is not None and not token_late:
        restart = _token()
    # 6. аплинк — с подтверждением человека; молча — только ключи признания
    # и аварийно (аплинк мёртв, конфиг того же устройства)
    if "uplink" in checked:
        retry = _uplink(c, parsed, gen, digest, applied, changed, wait, declined, failed, notes, asks) or retry
    else:
        _decide.release(c, "uplink")
    if bot is not None and token_late:
        restart = _token()                        # аплинк уже стоит — getMe дойдёт
    _pair(c, checked, applied, changed, failed, notes)
    # 9. шлюз, подключённый командой, у сервера новой формы: первый документ с env и
    # link доводит сопряжение и без токена бота — перезапуск агента полным (с ботом,
    # если токен приехал, без бота — если нет), тем же путём, что после токена
    if own == "bot" and "env" in applied and "link" in applied and s.join_doc_applied():
        restart = True
    sections = changed if changed and not failed else []
    # только бот сменён (раздел token прежней формы, bot — новой) — итог слал бы ещё
    # прежний, отозванный бот: его заменит сообщение после перезапуска на новом
    quiet = restart and set(changed) <= {"token", "bot"}
    with db.transaction():                            # поколение документа и его итог — одной записью
        if not failed:
            db.set_state(GWCFG_GEN_KEY, str(gen))
            db.set_state(GWCFG_HASH_KEY, digest)
        if (sections or notes) and not quiet:
            c.events.emit(ev.evt_gateway_cfg_applied, "", {"sections": sections, "notes": notes})
    s.invalidate_static()
    return {"ack": gwcfg.ack_build(gen, digest, applied=applied, wait=wait, declined=declined, failed=failed,
                                   retry=retry, names=form),
            "ask": asks, "changed": changed, "restart": restart}


def _admin(c: "Cfg", checked: Rec, gen: int, digest: str, applied: list[str], wait: Rec, declined: Rec,
           asks: list[str]) -> None:
    """Раздел администратора: совпал со стоящим — применён; от этого же
    серверного значения уже отказались — отклонён; иначе — вопрос человеку на
    шлюзе. Раздела у сервера нет (или форма прежняя) — висящий вопрос потерял
    смысл; привязки не трогаются. Сборка без идентичности раздела не знает."""
    if "admin" not in checked or c.identity is None:
        _decide.release(c, "admin")
        return
    value = checked["admin"]
    verdict, server_print = _decide.decide(c, "admin", value)
    if verdict != "ask":
        _decide.release(c, "admin")
    if verdict == "same":
        applied.append("admin")
    elif verdict == "declined":
        declined["admin"] = server_print
    else:
        held = _decide.wait(c).get("admin")
        _decide.hold(c, "admin", value, server_print, gen, digest)
        wait["admin"] = server_print
        if not held or held.get("server") != server_print:
            asks.append("admin")


def _uplink(c: "Cfg", parsed: Rec, gen: int, digest: str, applied: list[str], changed: list[str], wait: Rec,
            declined: Rec, failed: Rec, notes: list[str], asks: list[str]) -> bool:
    """Раздел аплинка; True — обвязка занята, сервер повторит."""
    retry = False
    # прерванная перезапуском транзакция — назад до сравнения: иначе
    # полуновое на диске сравнилось бы как «то же»
    recovered = c.uplink.recover()
    if recovered:
        notes.append(recovered)
    value = dict((parsed.get("sections") or {}).get("uplink") or {})
    verdict, server_print = c.uplink.decide(value)
    if verdict != "ask":
        _decide.release(c, "uplink")
    if verdict == "same":
        applied.append("uplink")
    elif verdict == "keys":
        res = c.uplink.keys_only(value)
        if res["ok"]:
            applied.append("uplink")
            changed.append("uplink")
        else:
            failed["uplink"] = res["error"]
            retry = retry or bool(res.get("busy"))   # обвязка занята — сервер повторит
    elif verdict == "declined":
        declined["uplink"] = server_print
    elif verdict in ("emergency", "fresh"):
        same = c.uplink.same_device(value)
        res = c.p.svc.uplink_apply(value, fresh=verdict == "fresh")
        if res.get("state") != "busy" and verdict == "emergency":
            c.uplink.emergency_at = time.monotonic()
        if res["ok"]:
            applied.append("uplink")
            if verdict == "emergency":
                notes.append(c.uplink.emergency_note(same))
            else:
                changed.append("uplink")          # первый аплинк шлюза, подключённого командой
                # обвязка ставилась без аплинка и ключей признания — заново
                # полным прогоном, уже с ними
                c.p.svc.reassert_guarded("первый аплинк шлюза, подключённого командой")
        else:
            # не «отвергнуто»: временная причина (пир ещё не поднят, DNS) —
            # раздел ждёт как вопрос, тик повторит аварийную попытку
            notes.append(c.uplink.fail_note(res))
            _decide.hold(c, "uplink", value, server_print, gen, digest)
            wait["uplink"] = server_print
            asks.insert(0, "uplink")
    else:
        held = _decide.wait(c).get("uplink")
        _decide.hold(c, "uplink", value, server_print, gen, digest)
        wait["uplink"] = server_print
        if not held or held.get("server") != server_print:
            asks.insert(0, "uplink")              # аплинк — первым в очереди
    return retry


def _pair(c: "Cfg", checked: Rec, applied: list[str], changed: list[str], failed: Rec, notes: list[str]) -> None:
    s = c.p.svc
    # 7. резерв: постоянный линк к резерву, доля ключа переезда, состояние
    # пересылки — молча; раздела у сервера нет — пары нет, линк снимается
    if s.has_reserve():
        try:
            res = s.reserve_apply(checked.get("reserve"))
        except Exception as e:                        # noqa: BLE001 — скрипт линка, файлы
            failed["reserve"] = str(e)[:200]
        else:
            if "reserve" in checked:
                applied.append("reserve")
            if res.get("changed"):
                changed.append("reserve")
            if res.get("note"):
                notes.append(res["note"])
    # 8. кворум: зонды к серверу и клону, состав, точка — молча; раздела нет — зонды снимаются
    if s.has_quorum():
        try:
            res = s.quorum_apply(checked.get("quorum"))
        except Exception as e:                        # noqa: BLE001 — скрипт зондов, файлы
            failed["quorum"] = str(e)[:200]
        else:
            if "quorum" in checked:
                applied.append("quorum")
            if res.get("changed"):
                changed.append("quorum")
            if res.get("note"):
                notes.append(res["note"])


def names(keys: Iterable[str]) -> str:
    return _doc_words.names(keys)


def mail_lines(c: "Cfg", note: Rec) -> list[str]:
    if note.get("state") == "ok":
        lines = [_doc_words.MAIL_OK]
    else:
        h = c.p.host
        lines = [_doc_words.mail_failed(h.mail_why(note.get('why') or ''), h.mail_fix_tail())]
    return lines


# ── очередь ответа: линк перезапускался, сессия умерла ───────────────────────

def ack_queue(c: "Cfg") -> list[Any]:
    raw = c.p.db().get_state_json(GWCFG_ACK_PENDING_KEY, [])
    if isinstance(raw, dict):
        raw = [raw] if raw else []
    return [a for a in (raw or []) if isinstance(a, dict)]


def ack_pending_put(c: "Cfg", ack: Rec) -> None:
    """В очередь, в конец: ответ на документ и ответ человека на вопрос не
    перетирают друг друга — уходят по порядку."""
    queue = ack_queue(c) + [{**ack, "at": c.clock.moment()}]
    c.p.db().set_state(GWCFG_ACK_PENDING_KEY, json.dumps(queue[-8:], ensure_ascii=False))


def ack_pending_get(c: "Cfg") -> Rec:
    queue = ack_queue(c)
    return queue[0] if queue else {}


def ack_pending_clear(c: "Cfg") -> None:
    """Первый из очереди ушёл."""
    queue = ack_queue(c)[1:]
    c.p.db().set_state(GWCFG_ACK_PENDING_KEY, json.dumps(queue, ensure_ascii=False) if queue else "")


def ack_pending_drop(c: "Cfg") -> None:
    """Вся очередь — прочь: новое подключение командой, ответы были прошлому
    серверу. Сервер ответ на чужой документ не отсеивает — отказ аплинка из
    него стал бы уведомлением новому."""
    if ack_queue(c):
        c.p.db().set_state(GWCFG_ACK_PENDING_KEY, "")


def answer_ack(answer: Rec) -> Rec | None:
    """Ответ серверу после решения человека: раздел — в applied или
    declined с отпечатком, поколение и отпечаток — документа, который спросил."""
    if not answer.get("ok"):
        return None
    section = answer["section"]
    # раздел только новой формы (администратор) — по её перечню, прочие — как прежде
    names = gwcfg.SECTIONS if section in gwcfg.SECTIONS else id1.SECTIONS
    if answer.get("failed"):
        return gwcfg.ack_build(answer["gen"], answer["hash"], failed={section: str(answer["failed"])}, names=names)
    if answer["accepted"]:
        return gwcfg.ack_build(answer["gen"], answer["hash"], applied=[section], names=names)
    return gwcfg.ack_build(answer["gen"], answer["hash"], declined={section: answer["print"]}, names=names)
