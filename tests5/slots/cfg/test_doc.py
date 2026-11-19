"""Сборка документа конфигурации шлюза (`slots.md` I.5, II.5.1, II.5.2; правила 3, 19, 22): что сервер кладёт в
каждый раздел `doc.SECTIONS` и откуда берёт — `configs` (имя сервера, собственный адрес, keepalive, конфиг устройства
слота уже в форме аплинка), `peers.ifaces` (подсеть пользователей), `devices.admin_addresses`, `resolver.users`,
`identity.admin`, `notify.mail.secret`, секрет токена бота шлюза, порт `Sections.of` для разделов резерва.

Документ смотрится так, как его видит шлюз: слово `cfg` разбирает `doc.parse`, проверяет проверка самого шлюза
(`check_conf.check_doc`).

Цена ошибки: шлюз получает документ, который сам же отвергнет целиком (ни один раздел не встанет); конфиг линка
с чужим адресом сервера или старым портом — шлюз стучится в закрытый порт и пропадает; токен бота, который
администратор не вводил, уезжает на шлюз; аплинк уходит в виде, в котором шлюз уведёт DNS всей машины в туннель;
разделы резерва подменяются своими — кворум и переезд шлюза ломаются.
"""
from __future__ import annotations

from awgbot.agent.wire.gwchan import check_conf, doc, prints, wgconf

from .._make import SERVER_HOST, TOKEN, link_of
from ._make import (CLIENT_SUBNET, MAIL, Sess, device_pub, first_doc, mail_on, reserve_section,
                    section_prints, uplink_text)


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


def test_mail_goes_only_with_a_mailbox(w):
    """Ящика у сервера нет — раздела нет (своё на шлюзе не трогается); есть — ровно ящик и серверы."""
    d = _doc(w)
    assert d.mail is None
    w.usable_slot(2)
    mail_on(w)
    d2 = first_doc(Sess(w, 2))
    assert d2.mail == doc.MailSec(login=MAIL.login, password=MAIL.password, imap_host=MAIL.imap_host,
                                  imap_port=MAIL.imap_port, smtp_host=MAIL.smtp_host, smtp_port=MAIL.smtp_port)


def test_the_bot_section_carries_the_token_entered_on_the_server(w):
    """Правило 22: раздел `bot` — токен, введённый на сервере кнопкой."""
    w.usable_slot(1)
    with w.admin_acts():
        w.slots.bot_put(1, TOKEN)
    d = first_doc(Sess(w, 1))
    assert d.bot == doc.BotSec(p="telegram", token=TOKEN)


def test_a_token_left_in_the_secrets_without_the_button_does_not_go(w):
    """Токен в секретах без отметки «введён кнопкой» (так его раскладывает перенос) шлюзу не шлётся: раздела нет."""
    w.usable_slot(1)
    w.token_put(1)
    d = first_doc(Sess(w, 1))
    assert d.bot is None, "на шлюз ушёл токен, которого администратор ему не давал"


def test_no_bot_goes_as_the_empty_provider(w):
    """«Без бота» — тот же раздел с пустым поставщиком: шлюз гасит своего бота, а не оставляет прежний."""
    w.usable_slot(1)
    with w.admin_acts():
        w.slots.bot_off(1)
    d = first_doc(Sess(w, 1))
    assert d.bot == doc.BotSec(p="")


def test_the_reserve_sections_are_carried_as_the_reserve_gave_them(w):
    """Разделы `reserve` и `quorum` — тело и отпечаток от порта `Sections.of(slot)`: слоты их не пересобирают, и
    отпечаток документа считается с отпечатком, который назвал резерв."""
    body, pr, sec = reserve_section()
    w.up.set("sections.of", lambda slot: {"reserve": (body, pr)})
    d = _doc(w)
    assert d.reserve == sec
    assert d.quorum is None, "раздел, которого резерв не дал, уехал"
    assert {"slot": 1} in w.trail.of("sections.of")
    assert d.hash == prints.doc_print(section_prints(d, {"reserve": pr}))


def test_without_the_reserve_sections_they_do_not_go(w):
    d = _doc(w)
    assert d.reserve is None and d.quorum is None


def test_the_document_print_is_the_print_of_its_sections(w):
    """Поле `hash` — `doc_print` от отпечатков разделов по их каноническому тексту: им шлюз называет в снимке, что
    стоит, и иначе сервер слал бы документ без конца."""
    mail_on(w)
    d = _doc(w)
    assert d.hash == prints.doc_print(section_prints(d))

