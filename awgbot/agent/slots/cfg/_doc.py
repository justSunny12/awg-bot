"""_doc.py — документ слота с поколением, что доставить, ответ шлюза, строка карточки."""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from awgbot.agent.kernel import keys
from awgbot.agent.kernel.transit import Notification
from awgbot.agent.slots import _awaited
from awgbot.agent.slots.cfg._desired import names, prints
from awgbot.agent.slots.chan._ports import Gw
from awgbot.agent.slots.chan.live import (CFG_ACK, CFG_BACKUP_NUDGED, CFG_ENV_ERR, CFG_GEN, CFG_HASH, CFG_TOKEN_TOLD,
                                          CFG_UPLINK_ERR, CFG_UPLINK_TOLD, CFG_WAIT_TOLD, key, log)
from awgbot.common import wgconf
from awgbot.common.gwchan import gwcfg
from awgbot.proto import events as ev

if TYPE_CHECKING:
    from awgbot.agent.slots.chan.ops import Chan

Rec = dict[str, Any]


def doc(c: "Chan", gw: Gw) -> Rec:
    """Документ слота с поколением: {gen, hash, sections, prints}. Поколение
    растёт, когда отпечаток документа отличается от запомненного; само по
    себе оно ничего не решает — шлюз применяет по отпечаткам."""
    form = names(c, gw.id)
    sections = c.cfg.desired(gw)
    got = prints(sections, form)
    digest = gwcfg.doc_print(got, form)
    gen_key = key(CFG_GEN, gw.id)
    hash_key = key(CFG_HASH, gw.id)
    gen = int(c.store.get(gen_key) or 0)
    if (c.store.get(hash_key) or "") != digest or not gen:
        gen += 1
        with c.store.tx():
            c.store.put(gen_key, str(gen))
            c.store.put(hash_key, digest)
        log.info("документ конфигурации: слот %s — поколение %s", gw.id, gen)
    return {"gen": gen, "hash": digest, "sections": sections, "prints": got, "form": form}


def ack(c: "Chan", slot_id: int) -> Rec:
    raw = c.store.get(key(CFG_ACK, slot_id)) or ""
    if not raw.startswith("{"):
        return {}
    try:
        got: Rec = json.loads(raw)
        return got
    except ValueError:
        return {}


def ack_in(c: "Chan", slot_id: int, body: Rec) -> Rec:
    """Ответ шлюза на документ — одним JSON в state: что применено, что ждёт
    человека (раздел → отпечаток серверного значения), что отклонено, что
    не применилось и почему, временный ли отказ."""
    form = names(c, slot_id)
    got = gwcfg.ack_parse(body, form)
    old = ack(c, slot_id)
    if old and old.get("hash") == got["hash"] and not got["retry"]:
        # ответ человека по одному разделу (или повторный ответ на тот же документ)
        # дополняет сохранённый, а не стирает ответы по остальным разделам
        done = set(got["applied"]) | set(got["declined"]) | set(got["failed"])
        got["applied"] = [s for s in form if s in set(old.get("applied") or []) | set(got["applied"])
                          and s not in set(got["declined"]) | set(got["failed"])]
        got["wait"] = {s: p for s, p in {**(old.get("wait") or {}), **got["wait"]}.items() if s not in done}
        got["declined"] = {s: p for s, p in {**(old.get("declined") or {}), **got["declined"]}.items()
                           if s not in set(got["applied"]) | set(got["failed"])}
        got["failed"] = {s: w for s, w in {**(old.get("failed") or {}), **got["failed"]}.items()
                         if s not in set(got["applied"]) | set(got["declined"])}
    got["at"] = c.now_iso()
    c.store.put(key(CFG_ACK, slot_id), json.dumps(got, ensure_ascii=False))
    if got["failed"]:
        log.warning("документ конфигурации: слот %s не применил %s", slot_id,
                    "; ".join(f"{k}: {v}" for k, v in got["failed"].items()))
    return got


def ack_take(c: "Chan", slot_id: int, body: Rec) -> tuple[Rec, list[Notification]]:
    """cfg_ack от слушателя: ответ сохранён (ack_in) и события о нём — когда
    в отказах впервые появился аплинк с этим отпечатком (повторный ответ с
    тем же отказом молчит). О каком отпечатке уже сказали — своим ключом:
    сохранённый ответ заменяется ответами с retry и ответами на другой
    документ, и по нему «впервые» не определить. Уведомлений ответ больше
    не несёт (пустой перечень — прежняя форма для вызывающих)."""
    got = c.cfg.ack_in(slot_id, body)
    told_key = key(CFG_UPLINK_TOLD, slot_id)
    declined = got["declined"].get("uplink")
    if declined and declined != (c.store.get(told_key) or ""):
        with c.store.tx():                          # отметка «сказано» и событие — одной записью
            c.store.put(told_key, declined)
            gw = c.p.slots.gateway(slot_id)
            if gw is not None:
                c.events.emit(ev.evt_gateway_uplink_declined, "", {"slot": _slot(c, gw)})
    failed_token = (got.get("failed") or {}).get("token") or (got.get("failed") or {}).get("bot")
    tok_key = key(CFG_TOKEN_TOLD, slot_id)
    if failed_token and not got.get("retry") and (c.store.get(tok_key) or "") != got["hash"]:
        with c.store.tx():
            c.store.put(tok_key, got["hash"])
            gw = c.p.slots.gateway(slot_id)
            if gw is not None:
                c.events.emit(ev.evt_gateway_token_apply_failed, "",
                              {"slot": _slot(c, gw), "reason": str(failed_token)})
    awaited(c, slot_id, got)
    return got, []


def awaited(c: "Chan", slot_id: int, got: Rec) -> None:
    """Разделы, ждущие решения человека на шлюзе без бота: раздел впервые ждёт с этим
    отпечатком — одно событие; ушёл из ожидания (решён по разделу, ответ на другой документ его
    не держит, ждёт уже другого значения) — ждущее снимается. О чём сказано — своим ключом
    (раздел → отпечаток), одной записью с событием: сохранённый ответ дополняется ответами по
    разделу и заменяется ответом на другой документ, «впервые» по нему не определить. Временный
    отказ («повтори») об ожидании ничего не говорит — его ответ не трогает ни отметку, ни нити.
    О шлюзе с ботом молчим: вопрос человек видит в чате бота шлюза."""
    if got.get("retry"):
        return
    told_key = key(CFG_WAIT_TOLD, slot_id)
    told = {s: str(p) for s, p in c.store.json(told_key, {}).items() if s in _awaited.SECTIONS}
    wait = {s: str(p) for s, p in (got.get("wait") or {}).items() if s in _awaited.SECTIONS and p}
    gone = [s for s in _awaited.SECTIONS if s in told and wait.get(s) != told[s]]
    new = [s for s in _awaited.SECTIONS if s in wait and told.get(s) != wait[s]]
    if not gone and not new:
        return
    gw = c.p.slots.gateway(slot_id) if new else None
    speak = gw is not None and _awaited.no_bot(c.p.slots.bot_off(slot_id), c.p.hooks.agent_caps(slot_id),
                                                c.p.hooks.snapshot(slot_id))
    keep = {s: p for s, p in told.items() if s not in gone}
    with c.store.tx():
        _awaited.withdraw_answers(c.events, slot_id, gone)
        if speak and gw is not None:
            for s in new:
                keep[s] = wait[s]
                _awaited.say_answer(c.events, s, _slot(c, gw), uplink_fp(c, gw, wait[s]) if s == "uplink" else "")
        c.store.put(told_key, json.dumps(keep, sort_keys=True) if keep else "")


def uplink_fp(c: "Chan", gw: Gw, want: str) -> str:
    """Отпечаток ключей аплинка, как в карточке слота, — только когда раздел у сервера сейчас
    тот, что ждёт на шлюзе (иначе назвали бы ключи другого конфига)."""
    up = c.cfg.uplink(gw)
    if not up or gwcfg.uplink_print(up.get("conf", ""), up.get("pubkey", ""), up.get("prev_pubkey", "")) != want:
        return ""
    return _uplink_fp(up)


def _uplink_fp(up: Rec) -> str:
    try:
        conf = wgconf.parse(up.get("conf", ""))
        fp: str = gwcfg.key_fp(keys.pubkey_or_empty(conf.get("Interface", "PrivateKey")),
                               conf.get("Peer", "PublicKey"))
        return fp
    except wgconf.WgConfError:
        return ""


def _slot(c: "Chan", gw: Gw) -> Rec:
    """Слот полем события: номер и имя с подписью, как на экранах."""
    return {"id": int(gw.id), "name": str(c.p.slots.display(gw))}


def due(c: "Chan", gw: Gw) -> Rec | None:
    """Что отправить слоту сейчас, или None. Решает расхождение отпечатков
    снимка с желаемым, не событие на сервере; раздел, который шлюз в последнем
    ответе назвал wait или declined с тем же отпечатком, повторно не шлётся —
    у почты и фразы это и есть «оставить своё». Снимка с cfg нет — молчим."""
    snap = c.p.hooks.snapshot(gw.id)
    if not isinstance(snap.get("cfg"), dict):
        return None
    got = doc(c, gw)
    if not diff(c, gw, got, snap["cfg"]):
        ack_follow(c, gw, got, snap["cfg"])
        if backup_question_nudge(c, gw, got):
            built: Rec = gwcfg.build(got["gen"], got["hash"], got["sections"], got["form"])
            return built
        return None
    out: Rec = gwcfg.build(got["gen"], got["hash"], got["sections"], got["form"])
    return out


def ack_follow(c: "Chan", gw: Gw, got: Rec, have: Rec) -> Rec:
    """Документ изменился без расхождения со стоящим (состав разделов
    сменился на сервере — раздел ушёл из документа): новый отпечаток шлюзу
    не уходит, и сохранённый ответ остался бы «на другой документ» — из
    карточки пропала бы дата применения, а удержание прежних отказов снялось
    бы. Такой ответ переписывается на новый отпечаток. Возвращает ответ."""
    was = ack(c, gw.id)
    if not was or was.get("hash") == got["hash"] or was.get("retry") or not have:
        return was
    was["hash"] = got["hash"]
    was["gen"] = max(int(was.get("gen") or 0), int(got["gen"]))
    # отказы прежнего документа уже ни о чём: расхождения нет — каждый раздел
    # либо совпал со стоящим, либо держится в wait/declined
    was["failed"] = {}
    c.store.put(key(CFG_ACK, gw.id), json.dumps(was, ensure_ascii=False))
    return was


def backup_question_nudge(c: "Chan", gw: Gw, got: Rec) -> bool:
    """Агент прежнего выпуска (без keep1) держит вопрос о ключевой фразе из
    раздела, которого у сервера больше нет: сам он снимет его только по
    следующему документу, а документ без расхождения не уходит. Один раз
    на отпечаток — документ отправляется и так."""
    was = ack(c, gw.id)
    held = {**(was.get("wait") or {}), **(was.get("declined") or {})}
    if "backup" not in held or "keep1" in c.p.hooks.agent_caps(gw.id):
        return False
    k = key(CFG_BACKUP_NUDGED, gw.id)
    if (c.store.get(k) or "") == got["hash"]:
        return False
    c.store.put(k, got["hash"])
    return True


def diff(c: "Chan", gw: Gw, got: Rec, have: Rec) -> list[str]:
    """Разделы, в которых желаемое расходится с отпечатками снимка и которые
    шлюз не держит в wait/declined с тем же отпечатком."""
    was = ack(c, gw.id)
    held = {**(was.get("wait") or {}), **(was.get("declined") or {})}
    # отказ на этот же документ (не временный) держится до смены отпечатка: повтор
    # того же документа дал бы тот же отказ, ещё один прогон обвязки и уведомление
    failed = set(was.get("failed") or {}) if was.get("hash") == got["hash"] and not was.get("retry") else set()
    if "*" in failed:
        return []
    out = []
    for name in got.get("form") or gwcfg.SECTIONS:
        want = got["prints"].get(name, "")
        if not want:
            # у сервера раздела нет — своё на шлюзе не трогаем; исключение —
            # reserve: пустой раздел и есть команда снять линк к резерву
            if name == "reserve" and str(have.get(name) or ""):
                out.append(name)
            continue
        if want == str(have.get(name) or ""):
            continue
        if name == "reserve" and str(have.get(name) or "") == reserve_print_v420(got):
            continue                                  # агент 4.2.0: отпечаток без имени второго сервера
        if held.get(name) == want or name in failed:
            continue                                  # ждёт человека, отклонено или отвергнуто — тот же документ
        out.append(name)
    return out


def reserve_print_v420(got: Rec) -> str:
    """Отпечаток раздела reserve так, как его считает агент 4.2.0: имя второго сервера
    (`peer_name`) он хранит, но в свой отпечаток не кладёт. Сервер же кладёт — и раздел
    считался расходящимся навсегда: документ того же отпечатка шлюз уже применил, а
    карточка держала «расходится … применятся сами». Смена одного имени у такого агента
    документ не тянет — имя доедет со следующей правкой раздела."""
    sec = (got.get("sections") or {}).get("reserve")
    if not sec or not sec.get("peer_name"):
        return ""
    out: str = gwcfg.reserve_print({**sec, "peer_name": ""})
    return out


def card(c: "Chan", gw: Gw, snap: Rec) -> Rec:
    """Что карточка слота знает о документе: поколение на шлюзе, что
    расходится, что отказано, что ждёт человека, что отклонено, когда
    применён текущий документ, почему не собран конфиг линка. Без
    запросов к шлюзу — только state; агент ниже 3.3.0 — пусто."""
    have = snap.get("cfg") if isinstance(snap.get("cfg"), dict) else {}
    out: Rec = {"gen": int(have.get("gen") or 0) if have else 0,
                "due": [], "failed": {}, "wait": [], "declined": [], "applied_at": "", "env_err": "", "link_err": "",
                "uplink_err": "", "uplink_fp": ""}
    if not snap or c.agent_outdated(gw.id):
        return out
    got = doc(c, gw)
    out["due"] = diff(c, gw, got, have) if have else []
    was = ack_follow(c, gw, got, have) if have and not out["due"] else ack(c, gw.id)
    # временный отказ («повтори») — не отказ: ни строки «не применил», ни даты применения
    current = bool(was) and was.get("hash") == got["hash"] and not was.get("retry")
    out["failed"] = dict(was.get("failed") or {}) if current else {}
    out["wait"] = [s for s, p in (was.get("wait") or {}).items() if p == got["prints"].get(s)] if current else []
    out["declined"] = [s for s, p in (was.get("declined") or {}).items() if p == got["prints"].get(s)]
    out["applied_at"] = str(was.get("at") or "") if current and not out["failed"] else ""
    out["env_err"] = c.store.get(key(CFG_ENV_ERR, gw.id)) or ""
    # документа нет вовсе — причина линка тогда прошлая, не показывается
    out["link_err"] = "" if out["env_err"] else c.p.hooks.link_error(gw.id)
    out["uplink_err"] = c.store.get(key(CFG_UPLINK_ERR, gw.id)) or ""
    if "uplink" in out["wait"] or "uplink" in out["declined"]:
        out["uplink_fp"] = _uplink_fp(got["sections"].get("uplink") or {})
    return out
