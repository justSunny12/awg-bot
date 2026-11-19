"""Применение документа сервера на шлюзе (`gw.md` §11 «Правила»; `gw/cfg/model.py`): проверка целиком до первого
действия, порядок разделов, транзакция env + link и её временные отказы, ответ `cfg_ack` очередью канала, тот же
документ — один раз, разделы резерва вне своей транзакции, памятка документа.

Цена ошибки: документ, применённый наполовину, — подсети соседей в юните и без них в линке («зелёная сверка при
неработающем доступе»); ответ, ушедший мимо очереди, пропадает с обрывом сессии — сервер шлёт документ без конца или
считает применённым то, чего нет; временный отказ, принятый за окончательный, — сервер не повторит и раздел не доедет
никогда; токен нового бота раньше аплинка на шлюзе без аплинка — бот не достучится до Telegram.
"""
from __future__ import annotations

import base64

import pytest

from awgbot.agent.gw.host.model import Applied, UplinkPut
from awgbot.agent.gw.reserve.model import Put
from awgbot.agent.wire.gwchan import doc, prints
from awgbot.proto.errors import ApiError

from ._make import (ADMIN, APPLIED, ENV, LINK_PRIV, MOVED_UPLINK, NEW_BOT, REJECTED, STANDING_UPLINK, TOKEN, Rig, document,
                    link_conf, mail, note_codes, quorum_sec, reserve_sec, section_prints, uplink)


def _no_writes(rig: Rig) -> None:
    assert rig.scene.writes() == [], f"шлюз тронут: {rig.scene.writes()}"


# ── проверка целиком до первого действия ─────────────────────────────────────

def test_one_bad_value_rejects_the_whole_document_and_touches_nothing(rig):
    """Плохое значение env — ни линк, ни почта, ни бот, ни аплинк, ни резерв не тронуты; серверу — отказ документа
    целиком («*») с кодом проверки; человеку — событие отказа с кодом и разделом."""
    d = document(env={**ENV, "LAN_MODE": "2"}, server=doc.ServerSec(name="srv-one"),
                 link=doc.LinkConf(conf=link_conf("vpn2.example.org:51821")), mail=mail(),
                 bot=doc.BotSec(p="telegram", token=TOKEN), uplink=MOVED_UPLINK, reserve=reserve_sec())
    ack = rig.send(d)
    _no_writes(rig)
    assert ack is not None, "на отвергнутый документ сервер не получил ответа"
    assert set(ack.failed) == {"*"} and ack.failed["*"].c == "lan_mode", ack.failed
    assert ack.applied == () and ack.wait == {} and ack.gen == d.gen and ack.hash == d.hash
    assert rig.scene.asked() == [], "вопрос задан по документу, который не прошёл проверку"
    [ev] = rig.events.of(REJECTED)
    assert ev.fields["reason"] == "lan_mode" and ev.fields["section"] == "env", ev.fields
    assert rig.events.of(APPLIED) == []


def test_link_keys_a_document_would_change_reject_the_whole_document(rig):
    """Ключи линка меняет только смена ключей: документ с другим ключом шлюза — отказ целиком, юнит не тронут."""
    other = link_conf().replace(LINK_PRIV, base64.b64encode(b"\x31" * 32).decode())
    assert other != link_conf()
    ack = rig.send(document(link=doc.LinkConf(conf=other), mail=mail()))
    _no_writes(rig)
    assert ack is not None and set(ack.failed) == {"*"}, ack
    assert ack.failed["*"].c == "link_keys_fixed", ack.failed


def test_a_rejected_document_is_not_remembered_as_applied(rig):
    """Памятка документа — только от принятого: иначе тот же документ после исправления на сервере не применился бы."""
    good = document(gen=3, server=doc.ServerSec(name="srv-one"))
    rig.send(good)
    rig.send(document(gen=4, env={**ENV, "LAN_MODE": "2"}))
    got = rig.api.document()
    assert (got.gen, got.digest) == (3, good.hash), got


# ── порядок разделов ─────────────────────────────────────────────────────────

def test_sections_are_applied_in_the_order_of_the_contract(rig):
    """Имя сервера → env + link → почта → администратор → бот → аплинк → резерв → кворум (`doc.SECTIONS`)."""
    rig.scene.box = None                                   # ящик не задан — почта молча
    d = document(server=doc.ServerSec(name="srv-one"), link=doc.LinkConf(conf=link_conf("vpn2.example.org:51821")),
                 mail=mail(), admin=ADMIN, bot=doc.BotSec(p="telegram", token=TOKEN),
                 uplink=uplink(prev=uplink(twin=True).pubkey), reserve=reserve_sec(), quorum=quorum_sec())
    ack = rig.send(d)
    want = ["gwhost.apply", "mail.put", "telegram.adapter_put", "gwhost.uplink_keys_put", "reserve.section_put",
            "reserve.quorum_put"]
    got = [w for w in rig.scene.writes() if w in want]
    assert got == want, f"порядок разделов нарушен: {got}"
    assert ack is not None and set(ack.applied) >= {"env", "link", "mail", "bot", "uplink", "reserve", "quorum"}, ack


def test_a_gateway_without_an_uplink_takes_its_first_uplink_before_the_bot_token(rig):
    """Шлюз, подключённый командой, без аплинка: первый аплинк — молча и раньше токена (иначе новый бот не выйдет к
    Telegram), с `fresh`; после — перевыставление обвязки поводом «первый аплинк»."""
    s = rig.scene
    s.up, s.fresh, s.phase = None, True, "linked"
    rig.send(document(bot=doc.BotSec(p="telegram", token=TOKEN), uplink=STANDING_UPLINK))
    w = s.writes()
    assert "gwhost.uplink_put" in w and "telegram.adapter_put" in w, w
    assert w.index("gwhost.uplink_put") < w.index("telegram.adapter_put"), f"токен раньше первого аплинка: {w}"
    assert s.calls("gwhost.uplink_put")[0]["fresh"] is True, "первый аплинк поставлен без признака fresh"
    whys = [a["why"] for a in s.calls("gwhost.reassert")]
    assert "first_uplink" in whys, f"после первого аплинка обвязка не перевыставлена: {whys}"
    assert s.asked() == [], "первый аплинк подключённого командой шлюза спрошен — ответить негде"


def test_a_gateway_with_an_uplink_keeps_the_bot_before_the_uplink(rig):
    rig.send(document(bot=doc.BotSec(p="telegram", token=TOKEN), uplink=uplink(prev=uplink(twin=True).pubkey)))
    w = rig.scene.writes()
    assert w.index("telegram.adapter_put") < w.index("gwhost.uplink_keys_put"), w


# ── транзакция env + link ────────────────────────────────────────────────────

def test_env_and_link_go_to_the_host_in_one_transaction(rig):
    new = doc.LinkConf(conf=link_conf("vpn2.example.org:51821"))
    rig.scene.applied = Applied(state="ok", changed=("link",), how="restarted")
    ack = rig.send(document(env=ENV, link=new))
    [call] = rig.scene.calls("gwhost.apply")
    assert dict(call["env"]) == ENV and call["link"] is not None
    assert prints.link_print(call["link"].conf) == prints.link_print(new.conf), "в линк ушло не присланное"
    assert ack is not None and {"env", "link"} <= set(ack.applied) and not ack.failed, ack


@pytest.mark.parametrize("how", ["refusal", "busy", "still_applying"])
def test_a_temporary_refusal_of_the_transaction_asks_the_server_to_repeat_and_tells_nobody(rig, how):
    """Обвязка занята (отказ `busy` либо `Applied.why` `busy`/`still_applying`) — ответ с `retry`, код `busy`; ни
    события итога, ни отказа документа: сервер повторит."""
    if how == "refusal":
        rig.scene.fail["gwhost.apply"] = ApiError("busy", {"why": "applying"})
    else:
        rig.scene.applied = Applied(state="retry", changed=(), how=None, why=how)     # type: ignore[arg-type]
    ack = rig.send(document(link=doc.LinkConf(conf=link_conf("vpn2.example.org:51821"))))
    assert ack is not None and ack.retry is True, ack
    assert [r.c for r in ack.failed.values()] and all(r.c == "busy" for r in ack.failed.values()), ack.failed
    assert rig.events.kinds() == [], f"временный отказ рассказан человеку: {rig.events.kinds()}"


def test_after_a_temporary_refusal_the_same_document_is_applied_again(rig):
    """Повтор сервера — тот же документ: «тот же документ второй раз не применяется» не должно его глотать."""
    d = document(link=doc.LinkConf(conf=link_conf("vpn2.example.org:51821")))
    rig.scene.applied = Applied(state="retry", changed=(), how=None, why="busy")
    rig.send(d)
    rig.scene.applied = Applied(state="ok", changed=("link",), how="syncconf")
    ack = rig.send(d)
    assert len(rig.scene.calls("gwhost.apply")) == 2, "повтор документа после временного отказа не применён"
    assert ack is not None and not ack.retry and "link" in ack.applied, ack


@pytest.mark.parametrize("put,code", [
    (UplinkPut(state="revert_pending", back_detail="DUMMY"), "uplink_revert_pending"),
    (UplinkPut(state="refused", why="DUMMY"), "uplink_refused"),
    (UplinkPut(state="reverted"), "uplink_reverted"),
    (UplinkPut(state="revert_failed", back_why="DUMMY"), "uplink_revert_failed"),
    (ApiError("busy", {"why": "applying"}), "uplink_busy"),
])
def test_a_silent_uplink_that_did_not_stand_waits_as_a_question_with_its_outcome(rig, put, code):
    """Первый аплинк шлюза, подключённого командой, не встал (в том числе откат отложен или обвязка занята) — не
    «отвергнуто»: раздел ждёт как вопрос, серверу `wait` без `retry`, исход — своим пояснением итога (прежний на
    месте, не вернулся, откат отложен — человеку это разные вещи)."""
    s = rig.scene
    s.up, s.fresh = None, True
    if isinstance(put, ApiError):
        s.fail["gwhost.uplink_put"] = put
    else:
        s.up_put = put
    ack = rig.send(document(uplink=STANDING_UPLINK))
    assert ack is not None and not ack.retry and "uplink" not in ack.applied and "uplink" not in ack.failed, ack
    assert ack.wait == {"uplink": prints.uplink_print(STANDING_UPLINK)}, ack
    assert s.asked() == ["uplink"], s.asked()
    [ev] = rig.events.of(APPLIED)
    assert note_codes(ev.fields) == [code], ev.fields
    assert [k for k, _ in rig.events.kinds()] == [APPLIED], "исход документа — событием аварийного правила"


@pytest.mark.parametrize("why,code", [("unit_write", "unit"), ("reassert", "unit"), ("link_write", "write"),
                                      ("link_refused", "link_down"), ("no_handshake", "link_down")])
def test_a_failed_transaction_is_answered_with_the_wire_code_and_without_retry(rig, why, code):
    """Внутренние коды обвязки уходят серверу кодами провода (`wire.md`, «коды применения документа»)."""
    rig.scene.applied = Applied(state="failed", changed=(), how=None, why=why, detail="DUMMY")   # type: ignore[arg-type]
    ack = rig.send(document(link=doc.LinkConf(conf=link_conf("vpn2.example.org:51821"))))
    assert ack is not None and not ack.retry, ack
    assert code in [r.c for r in ack.failed.values()], ack.failed
    assert "env" not in ack.applied


# ── ответ серверу ────────────────────────────────────────────────────────────

def test_the_answer_goes_through_the_channel_queue_with_the_generation_and_print(rig):
    d = document(gen=12, server=doc.ServerSec(name="srv-one"))
    ack = rig.send(d)
    assert ack is not None and (ack.gen, ack.hash) == (12, d.hash), ack
    assert rig.scene.sent_acks() == [], "ответ на документ ушёл мимо очереди — пропадёт с обрывом сессии"


def test_the_same_document_twice_is_applied_once(rig):
    """Повтор доставки (сессия умерла до ответа) — нечего менять. Сравнение со стоящим у транзакции env + link и у
    приёма разделов резерва — дело `gw.host` и `gw.reserve` (их зовут на каждом документе, они отвечают «без
    изменений»); сам модуль второй раз ничего не ставит и ни о чём не говорит."""
    d = document(link=doc.LinkConf(conf=link_conf("vpn2.example.org:51821")), mail=mail())
    first = rig.send(d)
    compared = {"gwhost.apply", "reserve.section_put", "reserve.quorum_put"}
    writes, told = list(rig.scene.writes()), list(rig.events.kinds())
    again = rig.send(d)
    extra = [w for w in rig.scene.writes()[len(writes):] if w not in compared]
    assert extra == [], f"тот же документ применён второй раз: {extra}"
    assert rig.events.kinds() == told, "о том же документе сказано второй раз"
    assert first is not None and again is not None and again.applied == first.applied, (first, again)


def test_the_part_has_no_hello_fields_and_parses_the_cfg_word(rig):
    p = rig.part()
    assert p.name() == "gw.cfg"
    assert dict(p.hello()) == {}, "часть документа назвала поля hello — их нет по договору"
    assert "cfg" in p.words()


def test_applied_sections_are_told_once_with_their_names(rig):
    rig.scene.box = None
    rig.send(document(server=doc.ServerSec(name="srv-one"), mail=mail()))
    [ev] = rig.events.of(APPLIED)
    assert {"server", "mail"} <= set(ev.fields["sections"]), ev.fields
    assert "mail_ok" in note_codes(ev.fields), ev.fields


def test_the_applied_unit_lines_are_named_one_by_one_not_as_one_word(rig):
    """Человек видит, какие настройки обвязки сменились (адреса администратора, порт канала…), а не одно слово
    «окружение»: в итоге — строки юнита строчными именами ключей, по порядку документа, рядом с разделами."""
    new_env = {**ENV, "ADMIN_IPS": "10.8.0.2 10.8.0.7", "LINK_CHANNEL_PORT": "8790"}
    rig.scene.applied = Applied(state="ok", changed=("LINK_CHANNEL_PORT", "ADMIN_IPS", "link"), how="restarted")
    rig.send(document(env=new_env, server=doc.ServerSec(name="srv-one"),
                      link=doc.LinkConf(conf=link_conf("vpn2.example.org:51821"))))
    [ev] = rig.events.of(APPLIED)
    assert list(ev.fields["sections"]) == ["server", "admin_ips", "link_channel_port", "link"], ev.fields


def test_a_transaction_refused_for_now_names_only_env_and_a_failed_one_names_env_and_link(rig):
    """Ключ отказа транзакции: временный — только `env` (остального в ответе нет); по существу — `env` и `link`."""
    new = doc.LinkConf(conf=link_conf("vpn2.example.org:51821"))
    rig.scene.applied = Applied(state="retry", changed=(), how=None, why="still_applying")
    later = rig.send(document(link=new, mail=mail()))
    assert later is not None and set(later.failed) == {"env"} and later.applied == () and later.retry, later
    rig.scene.applied = Applied(state="failed", changed=("link",), how=None, why="link_refused", detail="DUMMY")
    failed = rig.send(document(gen=8, link=new))
    assert failed is not None and set(failed.failed) == {"env", "link"} and not failed.retry, failed
    [ev] = rig.events.of(APPLIED)
    assert note_codes(ev.fields) == ["env_failed"] and list(ev.fields["sections"]) == [], ev.fields
    assert [n.get("names") for n in ev.fields["notes"]] == ["link"], \
        "пояснение не называет, что именно сервер прислал и что не применилось (в 4.2.0 называло)"


def test_a_failed_environment_names_the_settings_that_did_not_apply(rig):
    """Как в 4.2.0: «прислал конфигурацию (такие-то настройки), но она не применилась» — пояснение несёт имена
    строк обвязки строчными, по порядку договора, и текст системы."""
    rig.scene.applied = Applied(state="failed", changed=("LINK_CHANNEL_PORT", "ADMIN_IPS"), how=None,
                                why="nft_rejected", detail="DUMMY nft said no")
    rig.send(document(env=dict(ENV, ADMIN_IPS="198.51.100.70", LINK_CHANNEL_PORT="8790")))
    [ev] = rig.events.of(APPLIED)
    [note] = ev.fields["notes"]
    assert (note["code"], note["names"], note.get("os")) == ("env_failed", "admin_ips, link_channel_port",
                                                            "DUMMY nft said no")


@pytest.mark.parametrize("before,section,note,code", [
    ("", True, "up", "quorum_up"),
    ("x", False, "removed", "quorum_removed"),
])
def test_quorum_switched_on_or_off_is_a_note_of_the_document(rig, before, section, note, code):
    """«Кворум включён» и «кворум снят» — отдельными пояснениями итога (человек видел их и раньше)."""
    if before:
        rig.scene.rsv_prints = ("", prints.quorum_print(quorum_sec()))
    rig.scene.put_quo = Put(changed=True, note=note)            # type: ignore[arg-type]
    rig.send(document(quorum=quorum_sec()) if section else document())
    [ev] = rig.events.of(APPLIED)
    assert code in note_codes(ev.fields) and "quorum" in ev.fields["sections"], ev.fields


# ── памятка документа ────────────────────────────────────────────────────────

def test_before_any_document_the_memo_is_empty(rig):
    got = rig.api.document()
    assert got.gen == 0 and got.at is None and got.sections == (), got


def test_the_memo_names_generation_print_moment_and_section_states(rig):
    rig.scene.box = None
    d = document(gen=9, server=doc.ServerSec(name="srv-one"), mail=mail(), uplink=MOVED_UPLINK)
    rig.send(d)
    got = rig.api.document()
    assert (got.gen, got.digest) == (9, d.hash) and got.at == rig.clock.moment(), got
    states = {s.name: s.state for s in got.sections}
    assert states.get("mail") == "applied" and states.get("uplink") == "waiting", states


def test_the_server_name_comes_from_the_setting_then_from_the_document(make_rig):
    named = make_rig(settings={"app.gateway.server_name": "Home-VPS"})
    named.send(document(server=doc.ServerSec(name="srv-one")))
    assert named.api.document().server_name == "Home-VPS"
    plain = make_rig()
    plain.send(document(server=doc.ServerSec(name="srv-one")))
    assert plain.api.document().server_name == "srv-one"
    empty = make_rig()
    empty.send(document())
    assert empty.api.document().server_name == "", "имя для показа выдумано модулем — слово ставит показ"


# ── резерв и кворум ──────────────────────────────────────────────────────────

def test_the_reserve_and_quorum_sections_go_to_gw_reserve_outside_the_module_transaction(rig):
    """Подъём линка к резерву — до 120 с скриптом: внутри транзакции базы модуля он держал бы замок записи."""
    rig.send(document(reserve=reserve_sec(), quorum=quorum_sec()))
    [r] = rig.scene.calls("reserve.section_put")
    [q] = rig.scene.calls("reserve.quorum_put")
    assert prints.reserve_print(r["section"]) == prints.reserve_print(reserve_sec())
    assert prints.quorum_print(q["section"]) == prints.quorum_print(quorum_sec())
    assert rig.scene.txn_seen["reserve.section_put"] is False, "section_put позван внутри транзакции модуля"
    assert rig.scene.txn_seen["reserve.quorum_put"] is False, "quorum_put позван внутри транзакции модуля"


def test_a_document_without_the_reserve_section_takes_the_link_to_the_reserve_away(rig):
    """Пары больше нет (раздела `reserve` у сервера нет), а линк к резерву стоит — `section_put(None)`."""
    rig.scene.rsv_prints = (prints.reserve_print(reserve_sec()), "")
    rig.send(document(server=doc.ServerSec(name="srv-one")))
    assert [a["section"] for a in rig.scene.calls("reserve.section_put")] == [None], rig.scene.journal
    [ev] = rig.events.of(APPLIED)
    assert "reserve_removed" in note_codes(ev.fields), ev.fields


@pytest.mark.parametrize("note,code", [("up", "reserve_up"), ("reup", "reserve_reup"),
                                       ("link_failed", "reserve_link_failed")])
def test_the_outcome_of_the_reserve_section_is_a_note_of_the_document(rig, note, code):
    rig.scene.put_rsv = Put(changed=True, note=note, detail="DUMMY" if note == "link_failed" else "")  # type: ignore[arg-type]
    ack = rig.send(document(reserve=reserve_sec()))
    [ev] = rig.events.of(APPLIED)
    assert code in note_codes(ev.fields), ev.fields
    assert ack is not None and "reserve" in ack.applied, "отказ подъёма линка отверг раздел — повтор идёт тактом"


# ── сопряжение и шлюз без бота ───────────────────────────────────────────────

def test_the_first_document_during_pairing_finishes_the_pairing(rig):
    rig.scene.phase = "linked"
    rig.send(document(server=doc.ServerSec(name="srv-one")))
    assert rig.scene.calls("join.doc_applied"), "сопряжение не доведено первым документом"


def test_a_gateway_without_a_bot_answers_a_hanging_question_as_wait(rig):
    """Шлюз без бота: вопрос всё равно задаётся (ответ — `sudo awg-bot ask`), серверу — «ждёт решения на шлюзе»."""
    from awgbot.agent.channels.telegram.model import Adapter
    rig.scene.adapter = Adapter(on=False)
    ack = rig.send(document(uplink=MOVED_UPLINK))
    assert ack is not None and ack.wait == {"uplink": prints.uplink_print(MOVED_UPLINK)}, ack
    assert rig.scene.asked() == ["uplink"]


def test_the_answer_carries_prints_of_the_server_values_not_values(rig):
    rig.scene.box = None
    d = document(mail=mail(), uplink=MOVED_UPLINK)
    ack = rig.send(d)
    want = section_prints(d)
    assert ack is not None and ack.wait == {"uplink": want["uplink"]}, ack
    body = str(rig.scene.calls("channel.queue"))
    assert "PrivateKey" not in body and "DUMMY-mail-secret" not in body, "значение секрета ушло в ответе"


def test_bot_token_of_another_bot_is_probed_before_it_is_put(rig):
    rig.scene.probe_id = NEW_BOT
    rig.send(document(bot=doc.BotSec(p="telegram", token=TOKEN)))
    j = rig.scene.journal
    assert j.index("telegram.probe") < j.index("telegram.adapter_put"), j
