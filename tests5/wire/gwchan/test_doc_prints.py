"""Документ конфигурации шлюза (`gwchan/doc.py`) и его отпечатки (`gwchan/prints.py`).

Цена ошибки: раздел, который потерялся между сборкой и разбором, — шлюз не получает своего (или затирает своё,
когда раздел «пришёл пустым»); отпечаток, зависящий от того, чего шлюз не хранит (порядок, имя администратора,
смена ключей линка), — сервер шлёт документ заново на каждом такте; порядок разделов не тот — бот шлюза
поднимается раньше администратора.
"""
from __future__ import annotations

import dataclasses

import pytest

from awgbot.agent.wire.gwchan import doc, kinds, prints, reasons
from tests5.wire.gwchan import _make as M


def test_sections_order_and_lists():
    assert doc.SECTIONS == ("server", "env", "link", "mail", "watch", "admin", "bot", "uplink")
    assert doc.SECTIONS.index("admin") < doc.SECTIONS.index("bot"), "администратор применяется раньше бота"
    assert doc.SECTIONS.index("mail") < doc.SECTIONS.index("watch"), "письма включаются раньше ящика"
    assert doc.ENV_KEYS == ("CLIENT_SUBNET", "ADMIN_IPS", "LAN_MODE", "LAN_SUBNETS", "RESOLVER", "PEER_LAN_NETS",
                            "LINK_CHANNEL_PORT")
    assert doc.LINK_CONTRACT == "1" and doc.BOT_PROVIDER == "telegram"
    assert "token" not in doc.SECTIONS, "прежний раздел `token` вместо `bot`"


def test_full_document_round_trip():
    d = M.full_doc()
    body = doc.build(d)
    assert body["gen"] == 5 and body["hash"] == M.HEX16
    assert set(body) >= set(doc.SECTIONS)
    assert doc.parse(body) == d


@pytest.mark.parametrize("missing", doc.SECTIONS)
def test_a_section_that_is_none_does_not_travel(missing):
    d = dataclasses.replace(M.full_doc(), **{missing: None})
    body = doc.build(d)
    assert missing not in body, f"раздела {missing} нет у сервера, а он едет"
    assert getattr(doc.parse(body), missing) is None, "отсутствующий раздел разобрался значением («пусто» вместо «нет»)"


def test_parse_drops_unknown_sections_and_keys():
    body = doc.build(M.full_doc())
    body["token"] = "DUMMY"                        # прежний раздел 4.2.x
    body["zz_new"] = {"x": 1}
    got = doc.parse(body)
    assert got == M.full_doc()


def test_ack_round_trip():
    a = M.full_ack()
    assert doc.ack_parse(doc.ack_build(a)) == a


def test_ack_reasons_from_a_later_release_are_unknown_not_success():
    body = doc.ack_build(M.full_ack())
    body["failed"] = {"bot": {"c": "zz_future"}}
    got = doc.ack_parse(body)
    assert got.failed["bot"].c == reasons.UNKNOWN


def test_ack_drops_unknown_sections():
    body = doc.ack_build(M.full_ack())
    body["applied"] = list(body["applied"]) + ["zz_section"]
    body["failed"] = {**body["failed"], "zz_section": {"c": "write"}}
    got = doc.ack_parse(body)
    assert "zz_section" not in got.applied and "zz_section" not in got.failed


def test_ack_carries_no_fields_of_questions():
    """Вопросов на шлюзе нет: ответ на документ не несёт ни ждущего человека, ни отклонённого."""
    assert set(doc.ack_build(M.full_ack())) == {"gen", "hash", "applied", "failed", "retry", "unreverted"}
    assert set(kinds.WORDS["cfg_ack"].fields) == {"gen", "hash", "applied", "failed", "retry", "unreverted"}


def test_ack_with_the_fields_of_an_earlier_build_is_read():
    """Шлюз сборки, где поля `wait` и `declined` ещё ехали (пустыми), понятен: лишние поля слова пропускаются."""
    body = {**doc.ack_build(M.full_ack()), "wait": {"uplink": M.HEX16}, "declined": {}}
    got = doc.ack_parse(kinds.parse("gateway", {"t": "cfg_ack", **body}).body)
    assert got == M.full_ack()


# ── отпечатки ────────────────────────────────────────────────────────────────

def _hex16(p: str) -> bool:
    return len(p) == prints.PRINT_LEN and all(c in "0123456789abcdef" for c in p)


def test_section_print_form_and_empty_stub():
    p = prints.section_print("env", "A=1\n")
    assert _hex16(p)
    assert prints.section_print("env", "") == "", "заглушка (пустой текст) — пустой отпечаток"
    assert prints.section_print("env", "A=1\n") == p
    assert prints.section_print("link", "A=1\n") != p, "раздел не входит в отпечаток"
    assert prints.section_print("env", "A=2\n") != p
    assert prints.DOMAIN == "awgbot-cfg-v1"


def test_doc_print_follows_sections_order_not_mapping_order():
    a = {s: prints.section_print(s, s + "\n") for s in doc.SECTIONS}
    b = dict(reversed(list(a.items())))
    assert prints.doc_print(a) == prints.doc_print(b)
    assert _hex16(prints.doc_print(a))
    changed = dict(a, env=prints.section_print("env", "other\n"))
    assert prints.doc_print(changed) != prints.doc_print(a)


def test_env_text_is_ordered_and_normalized():
    text = prints.env_text(M.ENV)
    lines = text.splitlines()
    assert [ln.split("=", 1)[0] for ln in lines] == list(doc.ENV_KEYS)
    spaced = dict(M.ENV, ADMIN_IPS=" 10.8.0.2 ")
    assert prints.env_print(spaced) == prints.env_print(M.ENV), "пробелы по краям значения меняют отпечаток"


def test_mail_print_and_no_mailbox():
    """«Ящика нет» сервера, ящика нет на шлюзе и неполный ящик — один непустой отпечаток: сервер видит, что они
    сходятся, и не шлёт раздел без конца; ящик — другой отпечаток."""
    full = M.full_doc().mail
    assert isinstance(full, doc.MailSec) and _hex16(prints.mail_print(full))
    none = prints.mail_print(doc.NO_MAIL)
    assert _hex16(none), "«ящика нет» с пустым отпечатком — сервер счёл бы раздел отсутствующим"
    assert prints.mail_print(None) == none
    assert prints.mail_print(dataclasses.replace(full, login="")) == none
    assert none != prints.mail_print(full)
    other = dataclasses.replace(full, password="DUMMY-other")
    assert prints.mail_print(other) != prints.mail_print(full), "смена пароля ящика не видна по отпечатку"


def test_no_mailbox_goes_on_the_wire_as_none_and_comes_back():
    d = dataclasses.replace(M.full_doc(), mail=doc.NO_MAIL)
    body = doc.build(d)
    assert body["mail"] == {"none": True}
    assert doc.parse(body).mail == doc.NO_MAIL
    assert check_conf_doc(doc.parse(body)).mail == doc.NO_MAIL


def test_the_watch_print_follows_each_value_and_its_kind():
    w = dict(M.WATCH)
    base = prints.watch_print(w)
    assert _hex16(base)
    for key in doc.WATCH_KEYS:
        changed = {**w, key: "x" if isinstance(w[key], str) and w[key] != "x" else not w[key]
                   if isinstance(w[key], bool) else w[key] + 1}
        assert prints.watch_print(changed) != base, key
    assert prints.watch_print({**w, "resource_alerts.enabled": 1}) != base, "тумблер и число 1 — одно и то же"
    assert prints.watch_print(dict(reversed(list(w.items())))) == base, "отпечаток зависит от порядка ключей"


def test_bot_print_is_the_section_print_of_bot_text():
    sec = doc.BotSec(p="telegram", token="12345:DUMMYdummyDUMMYdummyDUMMYdummyDUMM")
    assert prints.bot_text(sec) == "p=telegram\ntoken=12345:DUMMYdummyDUMMYdummyDUMMYdummyDUMM\n"
    assert prints.bot_print(sec) == prints.section_print("bot", prints.bot_text(sec))


def test_admin_print_over_subjects_only():
    a = ({"p": "telegram", "s": "100000001", "h": "x"}, {"p": "telegram", "s": "100000002"})
    b = ({"p": "telegram", "s": "100000002", "h": "renamed"}, {"p": "telegram", "s": "100000001"})
    assert prints.admin_print(a) == prints.admin_print(b)
    assert prints.admin_print(a) != prints.admin_print(a[:1])


def test_link_print_ignores_stamp_and_comments_and_is_empty_for_garbage():
    stamped = "# awg-bot: контракт линка 1\n" + M.CONF
    assert prints.link_print(stamped) == prints.link_print(M.CONF) != ""
    commented = M.CONF.replace("[Peer]", "# note\n[Peer]")
    assert prints.link_print(commented) == prints.link_print(M.CONF)
    assert prints.link_print("not a conf") == "", "не разбирается — пусто («стоит не наш»)"


def test_uplink_and_server_prints():
    d = M.full_doc()
    assert _hex16(prints.uplink_print(d.uplink)) and _hex16(prints.server_print("srv-one"))
    assert prints.uplink_print(dataclasses.replace(d.uplink, prev_pubkey=M.WG_PUB)) != prints.uplink_print(d.uplink)


def test_key_fp_for_the_eyes():
    fp = prints.key_fp(M.WG_PUB, M.WG_PUB)
    assert fp == prints.key_fp(M.WG_PUB, M.WG_PUB) and fp
    assert prints.key_fp(M.WG_PUB) != prints.key_fp(M.B64KEY)


def check_conf_doc(d: doc.Doc) -> doc.Doc:
    from awgbot.agent.wire.gwchan import check_conf
    cidr, address = "10.99.99.0/30", "10.99.99.2/30"
    return check_conf.check_doc(dataclasses.replace(d, link=None, uplink=None), link_cidr=cidr, address=address)
