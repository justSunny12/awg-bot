"""Ответ шлюза на документ (`cfg_ack`; `slots.md` I.4 `cfg`/`cfg_ack`, I.4.3, II.7, II.11 правила 19, 21, 28, 46):
применено, отвергнут раздел кодом причины, ждёт решения человека на шлюзе, отклонено человеком, временный отказ;
события `answer_awaited`, `uplink_declined`, `token_apply_failed` — один раз на ожидание или отказ.

Цена ошибки: причина отказа шлюза теряется или превращается в «применено»; администратор получает «шлюз ждёт
ответа» на каждом снимке — или не получает вовсе у шлюза без бота, где спросить больше некому; у шлюза со своим
ботом сервер дублирует вопрос, который задаёт бот шлюза; ответ на прошлый документ выдаётся за ответ на нынешний.
"""
from __future__ import annotations

from awgbot.agent.slots import model as m
from awgbot.agent.wire.gwchan.reasons import Reason

from .._make import TOKEN, TOKEN_2, moment
from ._make import ADAPTERS, Sess, applied_cfg, doc_of, first_doc, mail_on, section_prints, settled

SLOT1 = {"id": 1, "name": "Pi1"}                 # поле `slot` события — ссылка `{id, name}` (вид `slot` каталога)


def _open(w, *, bot=False, mail=False, n=1):
    """Слот на связи с полученным документом; `bot` — у шлюза свой бот (адаптер в снимке), иначе снимок без
    адаптеров — «шлюз без бота»."""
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
    assert (c.gen_gateway, c.applied_at, c.failed, c.wait, c.declined) == (d.gen, moment(w.clock.now()), [], [], [])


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
    s.raw("cfg_ack", {"gen": d.gen, "hash": d.hash, "applied": [], "wait": {}, "declined": {},
                      "failed": {"env": {"c": "brand_new_code"}}})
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
    s.raw("cfg_ack", {"gen": d.gen - 1 if d.gen else 0, "hash": "0" * 16, "applied": [], "wait": {},
                      "declined": {}, "failed": {"env": {"c": "write"}}})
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
    s.ack(d, applied=["env"], wait={"mail": p["mail"]})
    s.settle()
    c = w.slots.cfg(1)
    assert (c.failed, c.retry, c.wait) == ([], False, ["mail"]), "отказ «повтори» залип под ответом шлюза"
    s.delta(cfg={"gen": d.gen, "env": p["env"]})
    again = [msg for msg in s.settle() if msg.kind == "cfg"]
    assert again and doc_of(again[-1]).hash == d.hash, "после временного отказа документ больше не уходит"


# ── ждёт решения человека ────────────────────────────────────────────────────

def test_a_gateway_without_a_bot_waiting_on_a_section_is_said_once(w):
    """Правило 28: у шлюза без бота спросить больше некому — одно событие на ожидание; тот же ответ снова —
    молча."""
    s, d = _open(w)
    up = section_prints(d)["uplink"]                 # ждёт значение этого документа (отпечаток его раздела)
    s.ack(d, applied=["env"], wait={"uplink": up})
    s.settle()
    s.ack(d, applied=["env"], wait={"uplink": up})
    s.settle()
    got = _ev(w, "evt_gateway_answer_awaited")
    assert [(e.variant, e.fields["slot"]) for e in got] == [("uplink", SLOT1)], got
    assert w.slots.cfg(1).wait == ["uplink"]


def test_the_uplink_wait_carries_the_key_print(w):
    """Вопрос об аплинке называет отпечаток ключей — администратор сверяет его глазами с экраном шлюза."""
    s, d = _open(w)
    s.ack(d, wait={"uplink": section_prints(d)["uplink"]})
    s.settle()
    fp = w.slots.cfg(1).uplink_print
    assert fp and len(fp) <= 9
    assert [e.fields.get("fp") for e in _ev(w, "evt_gateway_answer_awaited")] == [fp]


def test_a_gateway_with_its_bot_is_not_said_but_cfg_names_the_wait(w):
    """Правило 28 (новое к тесту): у шлюза со своим ботом вопрос задаёт его бот — события нет; строка карточки
    «ждёт решения на шлюзе» — есть, в том числе для раздела `admin`."""
    s, d = _open(w, bot=True)
    s.ack(d, applied=["env"], wait={"admin": section_prints(d)["admin"]})
    s.settle()
    assert "admin" in w.slots.cfg(1).wait
    assert _ev(w, "evt_gateway_answer_awaited") == [], "сервер продублировал вопрос бота шлюза"


def test_an_answer_on_one_section_withdraws_only_its_event(w):
    s, d = _open(w, mail=True)
    p = section_prints(d)
    s.ack(d, wait={"uplink": p["uplink"], "mail": p["mail"]})
    s.settle()
    assert sorted(e.variant for e in _ev(w, "evt_gateway_answer_awaited")) == ["mail", "uplink"]
    s.ack(d, applied=["uplink"], wait={"mail": p["mail"]})
    s.settle()
    threads = [t for t, _ in w.events("slots").withdrawn]
    assert "gateway_answer:1:uplink" in threads and "gateway_answer:1:mail" not in threads, threads
    assert w.slots.cfg(1).wait == ["mail"]


def test_a_human_answer_on_one_section_adds_to_the_kept_answer(w):
    """Правило 21: ответ человека по одному разделу дополняет сохранённый ответ — прочие ожидания остаются."""
    s, d = _open(w, mail=True)
    p = section_prints(d)
    s.ack(d, applied=["env"], wait={"uplink": p["uplink"], "mail": p["mail"]})
    s.settle()
    s.ack(d, declined={"uplink": p["uplink"]})
    s.settle()
    c = w.slots.cfg(1)
    assert (c.wait, c.declined) == (["mail"], ["uplink"]), "ответ по одному разделу стёр остальные"


# ── отклонено человеком ──────────────────────────────────────────────────────

def test_a_declined_uplink_is_said_once(w):
    s, d = _open(w)
    up = section_prints(d)["uplink"]
    s.ack(d, applied=["env"], declined={"uplink": up})
    s.settle()
    s.ack(d, applied=["env"], declined={"uplink": up})
    s.settle()
    assert [e.fields for e in _ev(w, "evt_gateway_uplink_declined")] == [{"slot": SLOT1}]
    assert w.slots.cfg(1).declined == ["uplink"]


def test_a_declined_section_is_not_sent_again_until_it_changes(w):
    """Отклонённое человеком значение тем же документом не повторяется: шлюз спрашивал бы снова и снова."""
    s, d = _open(w)
    s.ack(d, applied=["env"], declined={"uplink": "ab" * 8})
    s.settle()
    s.delta(egress_ok=True)
    assert [m for m in s.settle() if m.kind == "cfg"] == []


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
    s.ack(d, applied=["env"], failed={"bot": Reason("bot_unreachable")}, retry=True)
    s.settle()
    assert _ev(w, "evt_gateway_token_apply_failed") == [], "временный отказ мессенджера сказан как отказ токена"


def test_an_applied_token_says_nothing(w):
    s, d = _token_doc(w)
    settled(s, d)
    assert _ev(w, "evt_gateway_token_apply_failed") == []
