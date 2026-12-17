"""Ответ шлюза на документ (`cfg_ack` в ответ на `cfg`): применено, отвергнут раздел кодом причины, временный
отказ; ответ по одному разделу дополняет сохранённый; событие `token_apply_failed` — один раз на отказ.

Цена ошибки: причина отказа шлюза теряется или превращается в «применено»; ответ на прошлый документ выдаётся за
ответ на нынешний; ответ такта по одному разделу стирает отказы прочих; запись ответа прежней сборки (раздел ждёт
человека или отклонён) держит раздел вечно — шлюз его не получит никогда.
"""
from __future__ import annotations

from awgbot.agent.slots import model as m
from awgbot.agent.wire.gwchan import doc
from awgbot.agent.wire.gwchan.reasons import Reason

from .._make import TOKEN, TOKEN_2, moment
from ._make import ADAPTERS, Sess, applied_cfg, doc_of, first_doc, mail_on, section_prints, settled

SLOT1 = {"id": 1, "name": "Pi1"}                 # поле `slot` события — ссылка `{id, name}` (вид `slot` каталога)


def _open(w, *, bot=False, mail=False, n=1):
    """Слот на связи с полученным документом; `bot` — адаптер бота в снимке, иначе снимок без адаптеров (бот шлюза
    не работает)."""
    if mail:
        mail_on(w)
    w.usable_slot(n)
    s = Sess(w, n)
    s.snap(cfg={"gen": 0}, adapters=ADAPTERS if bot else [])
    return s, doc_of(s.until("cfg"))


def _ev(w, kind):
    return [e for e in w.events("slots").of(kind)]


# ── применено и отвергнуто ───────────────────────────────────────────────────

def test_an_applied_answer_records_the_gateway_generation_and_time(w):
    """Поколение на шлюзе — то, что шлюз назвал в снимке (`cfg.gen`, как в карточке 4.2.0); момент — ответа."""
    s, d = _open(w)
    s.ack(d, applied=["server", "env", "link"])
    s.delta(cfg=applied_cfg(d))
    s.settle()
    c = w.slots.cfg(1)
    assert (c.gen_gateway, c.applied_at, c.failed) == (d.gen, moment(w.clock.now()), [])


def test_a_refused_section_is_kept_with_its_reason_code(w):
    """Отказ раздела — кодом семейства `cfg` с данными к словам, текст системы отдельно: показ решает по коду, а не
    по подстроке."""
    s, d = _open(w)
    s.ack(d, applied=["env"], failed={"uplink": Reason("uplink_down", n=30), "link": Reason("write", d="No space")})
    s.settle()
    got = {f.section: f.why for f in w.slots.cfg(1).failed}
    assert got == {"uplink": m.GwReason(family="cfg", code="uplink_down", key="", n=30, detail=""),
                   "link": m.GwReason(family="cfg", code="write", key="", n=0, detail="No space")}


def test_an_unknown_code_of_a_newer_gateway_is_unknown_not_success(w):
    """Код вне перечня (более новый выпуск той же линии) — `unknown` с присланным в тексте: причина не теряется."""
    s, d = _open(w)
    s.raw("cfg_ack", {"gen": d.gen, "hash": d.hash, "applied": [], "failed": {"env": {"c": "brand_new_code"}}})
    s.settle()
    failed = w.slots.cfg(1).failed
    assert [(f.section, f.why.code) for f in failed] == [("env", "unknown")], "отказ шлюза пропал или стал успехом"
    assert "brand_new_code" in failed[0].why.detail


def test_a_whole_document_refusal_is_the_star_section(w):
    s, d = _open(w)
    s.ack(d, failed={"*": Reason("section_form", k="env")})
    s.settle()
    assert [(f.section, f.why.code, f.why.key) for f in w.slots.cfg(1).failed] == [("*", "section_form", "env")]


def test_an_answer_to_a_previous_document_is_not_the_answer(w):
    """Ответ на прошлый документ (другой отпечаток) в карточку нынешнего не идёт."""
    s, d = _open(w)
    s.raw("cfg_ack", {"gen": d.gen - 1 if d.gen else 0, "hash": "0" * 16, "applied": [],
                      "failed": {"env": {"c": "write"}}})
    s.settle()
    assert w.slots.cfg(1).failed == [], "ответ на прошлый документ выдан за ответ на нынешний"


def test_a_temporary_refusal_promises_a_repeat_and_the_document_goes_again(w):
    """`retry` — шлюз занят: сервер повторит сам — отметка «послано» снимается, и сверка доставки шлёт документ
    снова в той же сессии."""
    s, d = _open(w)
    s.ack(d, failed={"*": Reason("busy", n=5)}, retry=True)
    s.settle()
    assert w.slots.cfg(1).retry is True
    start = len(s.got)
    w.tick("slots.deliver")
    again = [m for m in s.got[start:] + s.settle() if m.kind == "cfg"]
    assert again and doc_of(again[-1]).hash == d.hash, "после временного отказа документ не повторён"


def test_a_temporary_refusal_does_not_stick_under_the_next_answer(w):
    """Временный отказ ответом не считается: «документ целиком» из ответа с `retry` не держится под следующим
    ответом на тот же документ — ни строкой «не применил», ни запретом доставки (иначе документ не ушёл бы больше
    никогда)."""
    s, d = _open(w, mail=True)
    p = section_prints(d)
    s.ack(d, failed={"*": Reason("busy", n=5)}, retry=True)
    s.settle()
    s.ack(d, applied=["env"])
    s.settle()
    c = w.slots.cfg(1)
    assert (c.failed, c.retry) == ([], False), "отказ «повтори» залип под ответом шлюза"
    s.delta(cfg={"gen": d.gen, "env": p["env"]})
    again = [msg for msg in s.settle() if msg.kind == "cfg"]
    assert again and doc_of(again[-1]).hash == d.hash, "после временного отказа документ больше не уходит"


# ── ответ по разделу, удержание отказом, запись прежней сборки ───────────────

def _but(d, name):
    """Разделы документа `d`, кроме `name`."""
    return [s for s in doc.SECTIONS if getattr(d, s) is not None and s != name]


def _stands_but(d, name):
    """Поле `cfg` снимка: стоит документ `d`, кроме раздела `name`."""
    return {k: v for k, v in applied_cfg(d).items() if k != name}


def test_an_answer_of_the_tick_on_one_section_adds_to_the_kept_answer(w):
    """Ответ такта шлюза по одному разделу (аварийная постановка аплинка после отказа документа) дополняет
    сохранённый ответ: отказ прочего раздела остаётся, раздел из ответа судит новый ответ."""
    s, d = _open(w)
    s.ack(d, applied=["env"], failed={"uplink": Reason("uplink_down", n=30), "link": Reason("write")})
    s.settle()
    s.ack(d, applied=["uplink"])
    s.settle()
    assert [f.section for f in w.slots.cfg(1).failed] == ["link"], "ответ по одному разделу стёр остальные"


def test_a_final_refusal_holds_the_section_until_the_document_changes(w):
    """Не временный отказ раздела держит его, пока документ тот же (повтор дал бы тот же отказ); новый документ
    раздел снова везёт."""
    s, d = _open(w)
    s.ack(d, applied=_but(d, "uplink"), failed={"uplink": Reason("uplink_down", n=30)})
    s.delta(cfg=_stands_but(d, "uplink"))
    assert [msg for msg in s.settle() if msg.kind == "cfg"] == [], "отвергнутый раздел ушёл тем же документом"
    assert w.slots.cfg(1).due == []
    with w.admin_acts():
        w.slots.bot_put(1, TOKEN)
    assert "uplink" in w.slots.cfg(1).due, "отказ прежнего документа держит раздел нового"


def test_a_record_of_an_earlier_build_holds_no_section(w):
    """Запись ответа сборки, где шлюз спрашивал человека (`wait`, `declined` с отпечатком раздела нынешнего
    документа), раздел не держит: документ уходит, шлюз применит молча; первый же ответ пишет запись без этих
    полей."""
    s, d = _open(w)
    up = section_prints(d)["uplink"]
    ctx = w.built.api._ctx
    with ctx.store.tx():
        ctx.store.state.put_json("gwcfg_ack", {
            "gen": d.gen, "hash": d.hash, "applied": _but(d, "uplink"), "wait": {"uplink": up},
            "declined": {"uplink": up}, "failed": {}, "retry": False, "unreverted": [], "at": w.clock.moment()}, 1)
    s.delta(cfg=_stands_but(d, "uplink"))
    s.settle()
    assert w.slots.cfg(1).due == ["uplink"], "запись прежней сборки держит раздел"
    s.ack(d, applied=["uplink"])
    s.settle()
    rec = ctx.store.state.obj("gwcfg_ack", 1)
    assert "wait" not in rec and "declined" not in rec, rec


# ── токен бота шлюза ─────────────────────────────────────────────────────────

def _token_doc(w, token=TOKEN):
    w.usable_slot(1)
    with w.admin_acts():
        w.slots.bot_put(1, token)
    s = Sess(w, 1)
    return s, first_doc(s)


def test_a_token_refused_by_the_messenger_is_said_once_per_document(w):
    s, d = _token_doc(w)
    s.ack(d, applied=["env"], failed={"bot": Reason("bot_refused", d="Unauthorized")})
    s.settle()
    s.ack(d, applied=["env"], failed={"bot": Reason("bot_refused", d="Unauthorized")})
    s.settle()
    got = _ev(w, "evt_gateway_token_apply_failed")
    assert [(e.fields["slot"], e.fields["reason"]) for e in got] == [(SLOT1, "bot_refused")], got
    assert got[0].fields.get("os") == "Unauthorized"
    with w.admin_acts():
        w.slots.bot_put(1, TOKEN_2)
    d2 = doc_of(s.until("cfg"))
    s.ack(d2, applied=["env"], failed={"bot": Reason("bot_refused")})
    s.settle()
    assert len(_ev(w, "evt_gateway_token_apply_failed")) == 2, "отказ нового токена не сказан"


def test_a_temporary_token_refusal_is_silent(w):
    s, d = _token_doc(w)
    s.ack(d, applied=["env"], failed={"bot": Reason("host")}, retry=True)
    s.settle()
    assert _ev(w, "evt_gateway_token_apply_failed") == [], "временный отказ мессенджера сказан как отказ токена"


def test_an_applied_token_says_nothing(w):
    s, d = _token_doc(w)
    settled(s, d)
    assert _ev(w, "evt_gateway_token_apply_failed") == []
