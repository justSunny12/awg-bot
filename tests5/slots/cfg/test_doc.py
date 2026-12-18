"""Сборка документа конфигурации шлюза: источники разделов, форма и отпечатки документа."""
from __future__ import annotations

from awgbot.agent.slots.cfg import desired
from awgbot.agent.wire.gwchan import check_conf, doc, prints, wgconf

from .._make import SERVER_HOST, TOKEN, link_of
from ._make import (CLIENT_SUBNET, MAIL, Sess, device_pub, first_doc, mail_on, section_prints,
                    uplink_text)


def _doc(w, n=1, **slot):
    w.usable_slot(n, **slot)
    return first_doc(Sess(w, n))


# ── когда документ уходит ────────────────────────────────────────────────────

def test_a_snapshot_without_prints_brings_the_document_the_gateway_accepts(w):
    """Шлюз назвал поколение без отпечатков — у него ничего не стоит: документ уходит, и проверка самого шлюза
    его принимает (иначе на шлюзе не встанет ни один раздел)."""
    d = _doc(w)
    _, _, cidr = link_of(1)
    check_conf.check_doc(d, link_cidr=cidr, address=w.gw_addr(1))
    assert d.env is not None and d.link is not None, "документ без обязательных разделов"


def test_no_document_goes_before_the_snapshot_names_its_prints(w):
    """Судить не по чему — не шлём: шлюз, не приславший снимка с полем `cfg`, мог уже всё получить."""
    w.usable_slot(1)
    s = Sess(w, 1)
    assert "cfg" not in [m.kind for m in s.settle()], "документ ушёл до снимка"
    s.snap(egress_ok=True)
    assert "cfg" not in [m.kind for m in s.settle()], "снимок без поля cfg сошёл за расхождение"


# ── разделы ──────────────────────────────────────────────────────────────────

def test_env_names_the_server_facts(w):
    """Раздел `env`: подсеть пользователей — интерфейса сервера (`peers.ifaces`), адреса администратора — все его
    устройства, порт канала — настройка слотов; без VPN-транзита подсетей, резолвера и соседей нет."""
    w.admin_device("Mac")
    d = _doc(w)
    assert d.env is not None
    assert d.env["CLIENT_SUBNET"] == CLIENT_SUBNET
    assert set(d.env["ADMIN_IPS"].split()) == {str(a) for a in w.devices.admin_addresses()}, \
        "шлюз пустит не те устройства администратора"
    assert (d.env["LAN_MODE"], d.env["LAN_SUBNETS"], d.env["RESOLVER"], d.env["PEER_LAN_NETS"]) == ("0", "", "", "")
    assert d.env["LINK_CHANNEL_PORT"] == "8787"


def test_env_with_vpn_transit_names_the_subnets_and_the_resolver(w):
    """С VPN-транзитом — подсети слота и резолвер, который слоты называют этому шлюзу в `Lan.resolver`."""
    d = _doc(w, lan=["192.168.50.0/24"], lan_mode=True)
    assert d.env is not None
    assert (d.env["LAN_MODE"], d.env["LAN_SUBNETS"]) == ("1", "192.168.50.0/24")
    resolver = w.slots.lan(1).resolver
    assert d.env["RESOLVER"] == (str(resolver) if resolver is not None else ""), \
        "резолвер документа разошёлся с тем, что показывает карточка"


def test_the_channel_port_follows_the_setting(make):
    w = make(settings={"app.routing.link_channel_port": 8899})
    d = _doc(w)
    assert d.env is not None and d.env["LINK_CHANNEL_PORT"] == "8899"


def test_the_link_is_the_gateway_side_with_the_own_host_and_the_link_port(w):
    """Раздел `link` — шлюзовая сторона линка (`link.slot_side`): ключи — те, что стоят, `Endpoint` — собственный
    адрес сервера и порт линка, keepalive — как у пиров (`configs.keepalive`), `AllowedIPs` — подсеть пользователей
    и /30 линка (правилом, а не из источника)."""
    d = _doc(w)
    assert d.link is not None
    conf = wgconf.parse(d.link.conf)
    _, port, cidr = link_of(1)
    assert conf.get("Interface", "PrivateKey") == w.gws[1].priv, "в документ ушёл не тот ключ линка"
    assert conf.get("Interface", "Address") == w.gw_addr(1)
    assert conf.get("Peer", "Endpoint") == f"{SERVER_HOST}:{port}"
    assert conf.get("Peer", "PersistentKeepalive") == "25"
    allowed = set(wgconf.split_list(conf.get("Peer", "AllowedIPs")))
    assert {CLIENT_SUBNET, cidr} <= allowed and "0.0.0.0/0" not in allowed, allowed


def test_the_endpoint_is_the_own_host_at_the_moment_of_the_build(w):
    """Правило 3: адрес — живое значение `configs.own_host` на момент сборки, не запомненное."""
    w.low.own_host = "198.51.100.7"
    d = _doc(w)
    assert d.link is not None
    assert wgconf.parse(d.link.conf).get("Peer", "Endpoint").startswith("198.51.100.7:")


def test_the_uplink_is_the_device_config_as_configs_gave_it(w):
    """Раздел `uplink` — конфиг устройства слота от `configs.of_gateway` (уже в форме аплинка: второй раз его не
    преобразуют) и открытый ключ этого устройства; прежнего ключа вне окна переезда нет."""
    d = _doc(w)
    device = w.device_of(1)
    assert d.uplink is not None
    assert (wgconf.canonical(wgconf.parse(d.uplink.conf), "uplink")
            == wgconf.canonical(wgconf.parse(uplink_text(device, w)), "uplink")), "конфиг аплинка переделан сервером"
    assert (d.uplink.pubkey, d.uplink.prev_pubkey) == (device_pub(device, w), "")
    assert {"device": device} in w.low.configs.calls_of("of_gateway")


def test_the_server_section_is_the_host_name_of_the_server(w):
    """Как в 4.2.0: раздел `server` — имя хоста сервера, а не имя сервера в приложении (оно по умолчанию не по
    форме раздела — шлюз остался бы без имени в строке линка)."""
    w.low.configs.reset("server_name").answer("server_name", "Сервер 1")
    d = _doc(w)
    assert d.server == doc.ServerSec(name="srv-one")


def test_a_host_name_out_of_shape_gives_no_server_section(w):
    w.dns.host = ""
    assert _doc(w).server is None


def test_the_admin_section_is_the_descriptor_of_the_admin(w):
    """Раздел `admin` — описатель администратора: его привязки, основная первой (аккаунт `telegram:1` стенда)."""
    d = _doc(w)
    assert d.admin is not None
    assert [(e["p"], e["s"]) for e in d.admin] == [("telegram", "1")]


def test_the_document_print_is_the_print_of_its_sections(w):
    """Поле `hash` — `doc_print` от отпечатков разделов по их каноническому тексту: им шлюз называет в снимке, что
    стоит, и иначе сервер слал бы документ без конца."""
    mail_on(w)
    d = _doc(w)
    assert d.hash == prints.doc_print(section_prints(d))



def test_document_has_no_bot_or_mail_with_any_token_or_mailbox(w):
    w.usable_slot(1)
    ctx = w.built.api._ctx
    for token_state in ("absent", "stored", "entered"):
        if token_state == "stored":
            w.token_put(1)
        elif token_state == "entered":
            with w.admin_acts():
                w.slots.bot_put(1, TOKEN)
        for mailbox in (None, MAIL):
            w.low.mail.reset("secret").answer("secret", mailbox)
            with ctx.store.snapshot():
                want = desired.want(ctx, ctx.store.rows.get(1))
            assert not {"bot", "mail"} & want.sections.keys()
            assert not {"bot", "mail"} & desired.body(1, want.digest, want.sections).keys()
