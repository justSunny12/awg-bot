"""Текст конфига как значение провода (`gwchan/wgconf.py`) и проверка формы разделов (`gwchan/check.py`).

Цена ошибки: текст, разобранный не так на одном из концов, — отпечаток `link` расходится и раздел ездит вечно;
перевод «текст → строки `Conf`», теряющий ключ, — служба хоста пишет конфиг без него; раздел, который сервер
пропустил, а шлюз отверг бы, — документ уезжает и не применяется; строгий разбор, ставший мягким (лишнее поле
`bot`, `admin`, ящика `join_ok`), — мусор в разделах, от которых зависят администратор и бот шлюза.
"""
from __future__ import annotations

import re

import pytest

from awgbot.agent.wire.gwchan import check, doc, wgconf
from tests5.wire.gwchan import _make as M

TEXT = ("[Interface]\nPrivateKey = " + M.WG_PUB + "\nAddress = 10.99.0.2/30\n\n"
        "[Peer]\nPublicKey = " + M.WG_PUB + "\nAllowedIPs = 10.99.0.1/32, 10.8.0.0/24\nEndpoint = 203.0.113.7:51820\n")


def test_stamp_literal_is_the_link_script_stamp():
    assert wgconf.STAMP_RE == r"^#\s*awg-bot:\s*контракт линка\s+(\d+)\s*$"
    assert re.match(wgconf.STAMP_RE, "# awg-bot: контракт линка 1").group(1) == "1"


def test_parse_reads_sections_in_order_and_stamp():
    p = wgconf.parse("# awg-bot: контракт линка 1\n" + TEXT)
    assert p.stamp == "1"
    assert [s for s, _ in p.sections] == ["Interface", "Peer"]
    assert p.get("Interface", "address") == "10.99.0.2/30", "ключ без учёта регистра"
    assert p.get("Peer", "Endpoint") == "203.0.113.7:51820" and p.get("Peer", "Nope") == ""
    assert p.count("Peer") == 1 and p.count("Interface") == 1


def test_render_and_parse_are_inverse_and_canonical_has_no_stamp():
    p = wgconf.parse(TEXT)
    text = wgconf.render(p, "link", stamp="1")
    assert text.splitlines()[0].startswith("#") and "контракт линка 1" in text.splitlines()[0]
    again = wgconf.parse(text)
    assert again.sections == p.sections and again.stamp == "1"
    c = wgconf.canonical(again, "link")
    assert "контракт" not in c and c == wgconf.canonical(p, "link")


@pytest.mark.parametrize("text,why", [("Key = 1\n", "text"), ("[Interface]\n[Other]\nA = 1\n", "text"),
                                      ("[Interface]\nAddress = 1\nAddress = 2\n", "dup"),
                                      ("[Interface]\nbad key! = 1\n", "key")])
def test_parse_refusals_by_code(text, why):
    with pytest.raises(wgconf.WgConfError) as e:
        wgconf.parse(text)
    assert e.value.why == why


def test_norm_and_split_list():
    """`norm` — пробелы по краям срезаны, внутри схлопнуты, запятые не трогаются; элементы списка — `split_list`."""
    assert wgconf.norm("  10.0.0.1/32 ,   10.8.0.0/24 ") == "10.0.0.1/32 , 10.8.0.0/24"
    assert wgconf.norm(None) == "" and wgconf.norm("\tA\n") == "A"
    assert wgconf.split_list("10.0.0.1/32, 10.8.0.0/24 ,") == ["10.0.0.1/32", "10.8.0.0/24"]


def test_is_pubkey():
    assert wgconf.is_pubkey(M.WG_PUB)
    assert not wgconf.is_pubkey(M.WG_PUB.rstrip("=")) and not wgconf.is_pubkey("x") and not wgconf.is_pubkey("")


def test_set_value_and_drop_keys():
    p = wgconf.parse(TEXT)
    wgconf.set_value(p, "Interface", "MTU", "1380")
    assert p.get("Interface", "MTU") == "1380"
    wgconf.set_value(p, "Interface", "Address", "10.99.0.6/30")
    assert p.get("Interface", "Address") == "10.99.0.6/30"
    q = wgconf.drop_keys(p, ["Endpoint", "MTU"])
    assert q.get("Peer", "Endpoint") == "" and q.get("Interface", "MTU") == ""
    assert p.get("Peer", "Endpoint"), "drop_keys испортил исходный разбор"


def test_text_to_conf_lines_and_back():
    conf = wgconf.to_lines("# awg-bot: контракт линка 1\n" + TEXT, "link")
    assert conf.kind == "link" and conf.stamp == "1"
    keys = [(ln.section, ln.index, ln.key) for ln in conf.lines]
    assert ("Interface", 0, "Address") in keys and ("Peer", 0, "AllowedIPs") in keys
    back = wgconf.from_lines(conf)
    assert wgconf.canonical(wgconf.parse(back), "link") == wgconf.canonical(wgconf.parse(TEXT), "link")


def test_two_peers_get_their_index():
    text = TEXT + "\n[Peer]\nPublicKey = " + M.WG_PUB + "\nAllowedIPs = 10.99.0.9/32\n"
    conf = wgconf.to_lines(text, "link")
    assert {ln.index for ln in conf.lines if ln.section == "Peer"} == {0, 1}


def test_too_many_lines_is_lines():
    from awgbot.core.link.model import CONF_LINES
    text = "[Interface]\n" + "".join(f"K{i} = {i}\n" for i in range(CONF_LINES + 1))
    with pytest.raises(wgconf.WgConfError) as e:
        wgconf.to_lines(text, "link")
    assert e.value.why == "lines"


def test_a_value_too_long_for_a_conf_line_is_value():
    text = "[Interface]\nI1 = " + "x" * 2000 + "\n"
    with pytest.raises(wgconf.WgConfError) as e:
        wgconf.to_lines(text, "link")
    assert e.value.why == "value"


# ── проверка разделов ────────────────────────────────────────────────────────

def test_check_env_accepts_the_sample_and_needs_every_key():
    assert dict(check.check_env(dict(M.ENV))) == M.ENV
    for k in M.ENV:
        with pytest.raises(check.CfgRefused) as e:
            check.check_env({kk: v for kk, v in M.ENV.items() if kk != k})
        assert e.value.section == "env" and e.value.code == "missing_key"


@pytest.mark.parametrize("key,value,code", [
    ("CLIENT_SUBNET", "8.8.8.0/24", "client_subnet"), ("CLIENT_SUBNET", "10.0.0.0/8", "client_subnet"),
    ("CLIENT_SUBNET", "10.8.0.0/30", "client_subnet"), ("ADMIN_IPS", "not-an-ip", "admin_ips"),
    ("LAN_MODE", "2", "lan_mode"), ("RESOLVER", "resolver.example.org", "resolver"),
    ("LAN_SUBNETS", "999.0.0.0/24", "lan_subnets"), ("PEER_LAN_NETS", "8.8.8.0/24", "peer_net_public"),
    ("PEER_LAN_NETS", "192.168.60.5/32", "peer_net_host"),
    ("PEER_LAN_NETS", "192.168.60.0/24 192.168.60.128/25", "peer_net_overlap"),
    ("LINK_CHANNEL_PORT", "0", "port"), ("LINK_CHANNEL_PORT", "65536", "port")])
def test_check_env_refusals_by_code(key, value, code):
    with pytest.raises(check.CfgRefused) as e:
        check.check_env(dict(M.ENV, **{key: value}))
    assert e.value.section == "env" and e.value.code == code
    assert all(isinstance(v, str) for v in e.value.data.values())


def test_check_env_empty_resolver_is_allowed_and_admin_ips_limit():
    assert check.check_env(dict(M.ENV, RESOLVER=""))["RESOLVER"] == ""
    many = ",".join(f"10.8.{i // 250}.{i % 250 + 1}" for i in range(check.ADMIN_IPS_MAX + 1))
    with pytest.raises(check.CfgRefused) as e:
        check.check_env(dict(M.ENV, ADMIN_IPS=many))
    assert e.value.code in ("too_many", "admin_ips")


def test_check_env_not_a_dict():
    with pytest.raises(check.CfgRefused) as e:
        check.check_env("x")
    assert e.value.code == "not_dict"


def test_check_bot_refuses_an_empty_provider():
    """Раздела «без бота» на проводе нет: пустой поставщик — тот же отказ, что чужой."""
    for raw in ({"p": ""}, {"p": "", "token": ""}):
        with pytest.raises(check.CfgRefused) as e:
            check.check_bot(raw)
        assert e.value.code == "bot_provider", raw


def test_check_bot_strict():
    assert check.check_bot({"p": "telegram", "token": "12345:DUMMYdummyDUMMYdummyDUMMYdummyDUMM"}).p == "telegram"
    with pytest.raises(check.CfgRefused) as e:
        check.check_bot({"p": "telegram", "token": "12345:DUMMYdummyDUMMYdummyDUMMYdummyDUMM", "x": 1})
    assert e.value.code == "extra_key"
    with pytest.raises(check.CfgRefused) as e:
        check.check_bot({"p": "slack", "token": "x"})
    assert e.value.code == "bot_provider"
    with pytest.raises(check.CfgRefused) as e:
        check.check_bot({"p": "telegram", "token": "short"})
    assert e.value.code == "bot_token"


def test_check_admin_and_server():
    assert check.check_admin(list(M.ADMIN)) == M.ADMIN
    with pytest.raises(check.CfgRefused) as e:
        check.check_admin([{"p": "telegram", "s": "1", "x": "y"}])
    assert e.value.section == "admin" and e.value.code == "admin_descriptor"
    assert check.check_server({"name": "srv-one"}).name == "srv-one"
    with pytest.raises(check.CfgRefused) as e:
        check.check_server({"name": "bad name!"})
    assert e.value.code == "server_name"


def test_check_mail():
    good = {"login": "box@example.org", "password": "DUMMY", "imap_host": "imap.example.org", "imap_port": 993,
            "smtp_host": "smtp.example.org", "smtp_port": 465}
    assert check.check_mail(good).imap_port == 993
    for k, v, code in (("password", "", "mail_password"), ("imap_host", "bad host!", "mail_host"),
                       ("smtp_port", 0, "port"), ("login", "x" * 300, "mail_login")):
        with pytest.raises(check.CfgRefused) as e:
            check.check_mail(dict(good, **{k: v}))
        assert e.value.code == code, (k, e.value.code)


@pytest.mark.parametrize(("field", "value", "code"), [
    ("login", "box@example.org\r", "mail_login"), ("login", "box\x00@example.org", "mail_login"),
    ("password", "DUMMY\rRCPT TO:<x@example.org>", "mail_password"), ("password", "DU\x00MMY", "mail_password"),
    ("password", "DUMMY\n", "mail_password")])
def test_a_control_character_in_the_mail_login_or_password_is_refused(field, value, code):
    """Логин и пароль лягут строкой файла настроек шлюза и уйдут в диалог SMTP: управляющий знак — отказ раздела."""
    good = {"login": "box@example.org", "password": "DUMMY", "imap_host": "imap.example.org", "imap_port": 993,
            "smtp_host": "smtp.example.org", "smtp_port": 465}
    with pytest.raises(check.CfgRefused) as e:
        check.check_mail(dict(good, **{field: value}))
    assert e.value.code == code


def test_a_password_with_spaces_and_symbols_is_fine():
    good = {"login": "box@example.org", "password": "p a s s ~!@#$%^&*()", "imap_host": "imap.example.org",
            "imap_port": 993, "smtp_host": "smtp.example.org", "smtp_port": 465}
    assert check.check_mail(good).password == "p a s s ~!@#$%^&*()"


def test_check_adapters_strict_and_limited():
    assert check.check_adapters([]) == ()
    assert len(check.check_adapters(M.ADAPTERS)) == 1
    with pytest.raises(check.CfgRefused):
        check.check_adapters([dict(M.ADAPTERS[0], extra=1)])
    with pytest.raises(check.CfgRefused):
        check.check_adapters([M.ADAPTERS[0]] * 5)


def test_check_join_box_strict():
    box = {"admin": list(M.ADMIN), "server_adapters": M.ADAPTERS, "slot": 3, "name": "gw-one"}
    got = check.check_join_box(box)
    assert got["slot"] == 3 and got["name"] == "gw-one"
    with pytest.raises(check.CfgRefused) as e:
        check.check_join_box(dict(box, extra="x"))
    assert e.value.code == "extra_key"
    for k in box:
        with pytest.raises(check.CfgRefused):
            check.check_join_box({kk: v for kk, v in box.items() if kk != k})
    with pytest.raises(check.CfgRefused):
        check.check_join_box(dict(box, slot=0))


def test_a_password_changed_only_by_spaces_changes_the_mail_print():
    """Пароль в отпечаток раздела идёт как есть: «a b» и «a  b» — разные пароли, шлюз обязан получить новый."""
    from awgbot.agent.wire.gwchan import prints
    base = {"login": "box@example.org", "imap_host": "imap.example.org", "imap_port": 993,
            "smtp_host": "smtp.example.org", "smtp_port": 465}
    one = prints.mail_print(check.check_mail(dict(base, password="a b")))
    two = prints.mail_print(check.check_mail(dict(base, password="a  b")))
    assert one != two


# ── раздел «ящика нет» и раздел наблюдения ───────────────────────────────────

def test_no_mailbox_is_exactly_none_true():
    assert check.check_mail({"none": True}) == doc.NO_MAIL
    for raw in ({"none": True, "login": "box@example.org"}, {"none": False}, {"none": 1}):
        with pytest.raises(check.CfgRefused) as e:
            check.check_mail(raw)
        assert e.value.section == "mail" and e.value.code == "extra_key", raw


def test_the_watch_section_takes_exactly_its_keys():
    assert check.check_watch(dict(M.WATCH)) == M.WATCH
    missing = {k: v for k, v in M.WATCH.items() if k != "app.timezone"}
    with pytest.raises(check.CfgRefused) as e:
        check.check_watch(missing)
    assert (e.value.code, e.value.key) == ("missing_key", "app.timezone")
    with pytest.raises(check.CfgRefused) as e:
        check.check_watch({**M.WATCH, "app.gateway.handshake_max_age": 60})
    assert (e.value.code, e.value.key) == ("extra_key", "app.gateway.handshake_max_age")
    with pytest.raises(check.CfgRefused) as e:
        check.check_watch("x")
    assert e.value.code == "not_dict"


@pytest.mark.parametrize("value", [[1], {"a": 1}, None, 1.5, "x" * (doc.WATCH_STR_MAX + 1), "Asia/\nX", 10**10])
def test_a_watch_value_not_of_its_kind_is_refused_by_key(value):
    with pytest.raises(check.CfgRefused) as e:
        check.check_watch({**M.WATCH, "app.timezone": value})
    assert (e.value.section, e.value.code, e.value.key) == ("watch", "watch_value", "app.timezone")


def test_a_watch_value_with_garbage_inside_refuses_the_whole_document():
    """Значение не того вида не превращается в «ключа нет»: форма отбрасывает его, проверка документа — отказ."""
    body = doc.build(M.full_doc())
    body["watch"] = {**M.WATCH, "app.gateway.monitor_minutes": [5]}
    parsed = doc.parse(body)
    assert "app.gateway.monitor_minutes" not in (parsed.watch or {})
    with pytest.raises(check.CfgRefused) as e:
        check.check_watch(dict(parsed.watch or {}))
    assert (e.value.code, e.value.key) == ("missing_key", "app.gateway.monitor_minutes")
