"""`iface`: конфиг интерфейса сервера — производное модели службы хоста.

Любая запись (`peer_put`, `peer_del`, `rebuild`, `addr_put`, `addr_del`) пишет файл целиком из
модели; строки вне модели после записи исчезают; секция `[Interface]` файла — истина: её
значения, правленые мимо службы хоста, переносятся в модель (на старте и при чтении модели),
файл ими не переписывается; `params`, `addrs`, `heads`, `image` отвечают из модели,
`conf_peers` и `allowed` — из файла. Перед `restart` и на старте файл пересобирается; на старте
пир файла, которого нет в модели, принимается в модель; пир не по правилу (`/32` из сетей
интерфейса) — нет. Модели нет — она принимается из файла целиком, с пирами; без закрытого
ключа или первой `Address` — `failed{read, path}`, файл не тронут.

Цена ошибки: дописанный руками `PostUp` исполнился бы от root при перезапуске интерфейса;
ключ и порт модели, вписанные поверх конфига, положенного восстановлением копии, — все
пользователи со старым открытым ключом сервера теряют связь при первой же правке пира, а
конфиги новых устройств несут ключ, которого нет у ядра; пир, дописанный при остановленной
службе хоста и выброшенный стартом, — устройство пользователя отрезано без следа, сверке
нечего ставить в карантин; недописанный файл при сбое записи — интерфейс сервера не
поднимется после перезагрузки.
"""
from __future__ import annotations

import os
import threading

from awgbot.core.iface.model import WATCH_MAX

from tests5.core.iface import _make as mk
from tests5.kit.core import outcome

CONF = f"{mk.AWG_DIR}/awg0.conf"
P1 = (mk.key(1), mk.PSK, "192.0.2.2/32")
P2 = (mk.key(2), None, "192.0.2.3/32")
OTHER_PRIV = mk.priv(0x21)                 # ключ сервера из восстановленной копии


def _start(core_system, peers=(P1,), text=None, extra_iface="", extra=""):
    body = text if text is not None else mk.conf_text(peers=peers, extra_iface=extra_iface, extra=extra)
    return mk.server(core_system, text=body)


def _pubs(peers):
    return sorted(p.pub for p in peers)


# ── запись — файл целиком из модели ──────────────────────────────────────────
def test_a_peer_put_writes_the_whole_file_from_the_model_without_hand_lines(core_system, core_as):
    k = _start(core_system, extra_iface="PostUp = iptables -A INPUT -j ACCEPT\nDNS = 192.0.2.53\nTable = 123\n"
                                        "SaveConfig = true\nFooBar = 1\n# комментарий человека\n")
    assert core_as("agent").call("iface.peer_put", iface="awg0", peer=mk.peer(2, "192.0.2.3/32")) is True
    text = mk.conf(core_system)
    for gone in ("PostUp", "DNS", "Table", "SaveConfig", "FooBar", "комментарий человека"):
        assert gone not in text, f"строка вне модели {gone!r} пережила запись:\n{text}"
    assert mk.key(1) in text and mk.key(2) in text and mk.SERVER_PRIV in text
    assert mk.values(text, "ListenPort") == ["40000"], text
    assert set(k.peers("awg0")) == {mk.key(1), mk.key(2)}, "новый пир не встал в ядро"
    assert k.quick() == [], "пир ставится без перезапуска интерфейса"


def test_a_commented_protocol_value_stays_commented_after_a_write(core_system, core_as):
    """`I1` сервера закомментирован: пересборка не включает его (протокол интерфейса сменился бы)."""
    _start(core_system)
    core_as("agent").call("iface.peer_put", iface="awg0", peer=mk.peer(2, "192.0.2.3/32"))
    lines = [ln.strip() for ln in mk.conf(core_system).splitlines() if "I1" in ln]
    assert lines and all(ln.startswith("#") for ln in lines), lines
    assert "0xc0ffee" in lines[0]


def test_a_line_added_by_hand_after_a_write_is_gone_at_the_next_write(core_system, core_as):
    _start(core_system)
    agent = core_as("agent")
    agent.call("iface.peer_put", iface="awg0", peer=mk.peer(2, "192.0.2.3/32"))
    core_system.file(CONF, mk.conf(core_system).replace("[Interface]\n", "[Interface]\nPostUp = touch /x\n", 1),
                     0o600)
    assert agent.call("iface.peer_del", iface="awg0", pub=mk.key(9)) is False, "пира 9 в модели не было"
    assert "PostUp" not in mk.conf(core_system), "файл, разошедшийся с моделью, не пересобран записью"


def test_a_peer_del_of_an_absent_peer_still_takes_a_hand_written_peer_out_of_the_file(core_system, core_as):
    _start(core_system)
    agent = core_as("agent")
    agent.call("iface.params", iface="awg0")
    core_system.file(CONF, mk.conf(core_system) + f"\n[Peer]\nPublicKey = {mk.key(7)}\nAllowedIPs = 192.0.2.77/32\n",
                     0o600)
    assert agent.call("iface.peer_del", iface="awg0", pub=mk.key(5)) is False
    assert mk.key(7) not in mk.conf(core_system)


def test_the_file_is_replaced_whole_and_no_half_written_file_is_left(core_system, core_as):
    """Рядом остаётся только прежний текст (`.bak`) — след прошлой записи, а не недописанный файл."""
    _start(core_system)
    agent = core_as("agent")
    agent.call("iface.params", iface="awg0")
    before = set(os.listdir(core_system.path(mk.AWG_DIR)))
    ino, text = os.stat(core_system.path(CONF)).st_ino, core_system.read(CONF)
    agent.call("iface.peer_put", iface="awg0", peer=mk.peer(2, "192.0.2.3/32"))
    left = set(os.listdir(core_system.path(mk.AWG_DIR))) - {"awg0.conf.bak"}
    assert left == before - {"awg0.conf.bak"}, "рядом с конфигом остался временный файл"
    assert core_system.read(CONF + ".bak") == text, "рядом лежит не прежний текст конфига"
    assert core_system.mode(CONF + ".bak") & 0o077 == 0, "прежний текст с закрытым ключом открыт группе или всем"
    assert os.stat(core_system.path(CONF)).st_ino != ino, "файл переписан на месте, а не подменой"
    assert core_system.mode(CONF) & 0o077 == 0, "конфиг с закрытым ключом открыт группе или всем"


def test_the_model_lies_root_only_in_the_state_directory(core_system, core_as):
    """В модели закрытый ключ интерфейса и общие ключи пиров — те же секреты, что в конфиге."""
    _start(core_system)
    core_as("agent").call("iface.peer_put", iface="awg0", peer=mk.peer(2, "192.0.2.3/32"))
    top = core_system.path(mk.CORE_STATE)
    holders = []
    for dirpath, _dirs, files in os.walk(top):
        for name in files:
            real = os.path.join(dirpath, name)
            with open(real, "rb") as f:
                if mk.SERVER_PRIV.encode() in f.read():
                    holders.append(real)
    assert holders, "модели интерфейса в каталоге состояния службы хоста нет"
    for real in holders:
        assert os.stat(real).st_mode & 0o077 == 0, f"файл модели открыт: {real}"
        assert os.stat(os.path.dirname(real)).st_mode & 0o077 == 0, f"каталог модели открыт: {real}"


def test_two_parallel_puts_on_one_interface_lose_no_peer(core_system, core_as):
    _start(core_system)
    agent = core_as("agent")
    agent.call("iface.params", iface="awg0")
    errors: list[BaseException] = []

    def put(n, ip4):
        try:
            agent.call("iface.peer_put", iface="awg0", peer=mk.peer(n, ip4))
        except BaseException as e:            # noqa: BLE001
            errors.append(e)
    threads = [threading.Thread(target=put, args=(n, f"192.0.2.{10 + n}/32")) for n in (3, 4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert not errors, errors
    text = mk.conf(core_system)
    assert mk.key(3) in text and mk.key(4) in text, "одна из параллельных записей потерялась"
    assert {mk.key(3), mk.key(4)} <= {p.pub for p in agent.call("iface.image", iface="awg0").peers}


# ── чтения: из модели и из файла ─────────────────────────────────────────────
def test_reads_of_the_model_follow_a_hand_edit_of_the_interface_section_and_reads_of_the_file_see_the_peer(
        core_system, core_as):
    _start(core_system)
    agent = core_as("agent")
    assert agent.call("iface.params", iface="awg0").port == 40000
    edited = mk.conf(core_system).replace("40000", "40999").replace("192.0.2.1/24", "192.0.2.1/25")
    edited += f"\n[Peer]\nPublicKey = {mk.key(7)}\nAllowedIPs = 192.0.2.77/32\n"
    core_system.file(CONF, edited, 0o600)

    assert agent.call("iface.params", iface="awg0").port == 40999, "секция [Interface] файла — истина"
    assert agent.call("iface.addrs", iface="awg0") == ("192.0.2.1/25",)
    [head] = [h for h in agent.call("iface.heads") if h.name == "awg0"]
    assert (head.port, head.addrs, head.table_off, head.joining) == (40999, ("192.0.2.1/25",), False, False), head
    image = agent.call("iface.image", iface="awg0")
    assert image.port == 40999 and mk.key(7) not in _pubs(image.peers), "пиры ведёт модель, не ручная правка"

    assert _pubs(agent.call("iface.conf_peers", iface="awg0")) == sorted([mk.key(1), mk.key(7)]), \
        "conf_peers — из файла: ручная правка видна сверке"
    assert "192.0.2.77/32" in agent.call("iface.allowed", iface="awg0")


def test_params_carry_the_public_key_port_and_protocol_values_with_commented_ones(core_system, core_as):
    _start(core_system)
    got = core_as("agent").call("iface.params", iface="awg0")
    assert got.pub == mk.pub_of(mk.SERVER_PRIV) and got.port == 40000, got
    opts = {o.key: o.value for o in got.opts}
    assert opts.get("Jc") == "4" and opts.get("H4") == "404", opts
    assert opts.get("I1") == "<b 0xc0ffee>", "закомментированный I1 нужен конфигам устройств"
    assert mk.SERVER_PRIV not in repr(got)


def test_image_is_the_interface_with_its_keys_from_the_model(core_system, core_as):
    _start(core_system, peers=(P1, P2))
    img = core_as("agent").call("iface.image", iface="awg0")
    assert (img.name, img.addr, img.port, img.priv) == ("awg0", "192.0.2.1/24", 40000, mk.SERVER_PRIV), img
    assert {(p.pub, p.psk, p.ip) for p in img.peers} == {(mk.key(1), mk.PSK, "192.0.2.2"),
                                                         (mk.key(2), None, "192.0.2.3")}


# ── перезапуск ───────────────────────────────────────────────────────────────
def test_restart_rebuilds_the_file_first_so_a_hand_postup_never_runs(core_system, core_as):
    k = _start(core_system)
    agent = core_as("agent")
    agent.call("iface.params", iface="awg0")
    core_system.file(CONF, mk.conf(core_system).replace("[Interface]\n", "[Interface]\nPostUp = touch /pwn\n", 1),
                     0o600)
    assert agent.call("iface.restart", iface="awg0") is None
    assert "PostUp" not in mk.conf(core_system)
    assert k.get()["ifaces"]["awg0"].get("ups") == [], "awg-quick поднял интерфейс по файлу с ручным PostUp"
    assert [v for v, _n in k.quick()] == ["down", "up"], k.quick()


def test_restart_brings_the_interface_up_even_when_down_fails(core_system, core_as):
    k = _start(core_system)
    k.down("awg0")                                      # интерфейс уже опущен: down отказывает
    core_as("agent").call("iface.restart", iface="awg0")
    assert "awg0" in k.get()["ifaces"]


def test_restart_whose_up_fails_is_failed_without_the_key(core_system, core_as):
    k = _start(core_system)
    k.fail("quick-up", err=f"awg-quick: bad key {mk.SERVER_PRIV}\n")
    err = core_as("agent").refused("iface.restart", iface="awg0")
    assert err.name == "failed", err
    assert mk.SERVER_PRIV not in repr(err.data)


def test_restart_of_an_interface_without_config_is_invalid_before_any_program(core_system, core_as):
    k = mk.Kernel(core_system)
    err = core_as("agent").refused("iface.restart", iface="awg0")
    assert err.name == "invalid", err
    assert k.quick() == []


# ── старт службы хоста ───────────────────────────────────────────────────────
def test_without_a_model_the_service_takes_it_from_the_file(core_system, core_as):
    _start(core_system, peers=(P1, P2))
    img = core_as("agent").call("iface.image", iface="awg0")
    assert _pubs(img.peers) == sorted([mk.key(1), mk.key(2)])


def test_the_start_takes_a_peer_written_while_it_stood_into_the_model(core_system, core_env):
    """Пир, дописанный при остановленной службе хоста, стартом не выбрасывается: он в модели, в
    файле и в ядре — судьбу решает сверка агента."""
    k = _start(core_system)
    first, _agent = mk.start(core_env)
    first.close()
    core_system.file(CONF, mk.conf(core_system) + f"\n[Peer]\nPublicKey = {mk.key(7)}\nAllowedIPs = 192.0.2.77/32\n",
                     0o600)
    k.up("awg0", peers={mk.key(1): {"allowed": ["192.0.2.2/32"]}, mk.key(7): {"allowed": ["192.0.2.77/32"]}})
    new, agent = mk.start(core_env)
    try:
        assert mk.key(7) in _pubs(agent.call("iface.image", iface="awg0").peers), "чужой пир не принят в модель"
        assert mk.key(7) in mk.conf(core_system), "чужой пир выброшен из файла стартом"
        assert mk.key(7) in k.peers("awg0"), "чужой пир снят с ядра стартом"
    finally:
        new.close()


def test_the_start_rebuilds_the_file_and_leaves_a_peer_out_of_rule_and_hand_lines_out(core_system, core_env, caplog):
    _start(core_system)
    first, _agent = mk.start(core_env)
    first.close()
    bad = [(mk.key(7), "192.0.2.0/28"), (mk.key(8), "192.0.2.80/32, 192.0.2.81/32"), (mk.key(9), "203.0.113.9/32")]
    text = mk.conf(core_system).replace("[Interface]\n", "[Interface]\nPostUp = touch /pwn\n", 1)
    text += "".join(f"\n[Peer]\nPublicKey = {pub}\nPresharedKey = {mk.PSK}\nAllowedIPs = {ips}\n" for pub, ips in bad)
    core_system.file(CONF, text, 0o600)
    caplog.set_level("DEBUG")
    new, agent = mk.start(core_env)
    try:
        img = agent.call("iface.image", iface="awg0")
        assert _pubs(img.peers) == [mk.key(1)], "пир не по правилу /32 принят в модель"
        after = mk.conf(core_system)
        assert "PostUp" not in after and not any(pub in after for pub, _ in bad), after
        assert all(mk.PSK not in r.getMessage() and mk.SERVER_PRIV not in r.getMessage() for r in caplog.records), \
            "строка журнала о пире не по правилу несёт значение ключа"
    finally:
        new.close()


def test_a_restored_config_replaces_the_model_when_the_model_was_taken_off(core_system, core_env):
    """Восстановление копии кладёт конфиг при остановленной службе хоста и снимает модель: модель
    принимается заново из положенного файла."""
    _start(core_system)
    first, _agent = mk.start(core_env)
    first.close()
    core_system.file(CONF, mk.conf_text(port=41111, peers=[P2]), 0o600)
    mk.drop_models(core_system)
    new, agent = mk.start(core_env)
    try:
        img = agent.call("iface.image", iface="awg0")
        assert img.port == 41111 and _pubs(img.peers) == [mk.key(2)], img
    finally:
        new.close()


def test_a_config_without_a_private_key_has_no_model_and_is_not_touched(core_system, core_as):
    _start(core_system, text=mk.conf_text(priv_key=None, peers=[P1], extra_iface="PostUp = true\n"))
    before = core_system.read(CONF)
    err = core_as("agent").refused("iface.peer_put", iface="awg0", peer=mk.peer(2, "192.0.2.3/32"))
    outcome.assert_refusal(err, "failed", "read")
    assert core_system.logical(err.data.get("path", "")) == CONF, err
    assert core_system.read(CONF) == before, "файл без модели тронут"
    for op, kw in (("iface.params", {"iface": "awg0"}), ("iface.image", {"iface": "awg0"})):
        outcome.assert_refusal(core_as("agent").refused(op, **kw), "failed", "read")


def test_a_config_without_a_first_address_has_no_model(core_system, core_as):
    _start(core_system, text=mk.conf_text(addrs=(), peers=[P1]))
    outcome.assert_refusal(core_as("agent").refused("iface.image", iface="awg0"), "failed", "read")


def test_the_model_is_taken_at_the_next_operation_once_the_file_is_fixed(core_system, core_as):
    _start(core_system, text=mk.conf_text(priv_key=None, peers=[P1]))
    agent = core_as("agent")
    agent.refused("iface.image", iface="awg0")
    core_system.file(CONF, mk.conf_text(peers=[P1]), 0o600)
    assert agent.call("iface.image", iface="awg0").priv == mk.SERVER_PRIV


# ── адреса ───────────────────────────────────────────────────────────────────
def test_addr_put_goes_after_the_first_address_into_the_file_and_onto_the_interface(core_system, core_as):
    k = _start(core_system)
    agent = core_as("agent")
    assert agent.call("iface.addr_put", iface="awg0", cidr="198.51.100.1/26") is True
    assert agent.call("iface.addrs", iface="awg0") == ("192.0.2.1/24", "198.51.100.1/26")
    assert mk.values(mk.conf(core_system), "Address") == ["192.0.2.1/24", "198.51.100.1/26"]
    assert "198.51.100.1/26" in k.get()["ifaces"]["awg0"]["addrs"]


def test_addr_put_of_a_present_address_is_false_but_sets_it_on_the_interface_again(core_system, core_as):
    k = _start(core_system)
    agent = core_as("agent")
    agent.call("iface.addr_put", iface="awg0", cidr="198.51.100.1/26")
    w = k.get()
    w["ifaces"]["awg0"]["addrs"] = ["192.0.2.1/24"]
    k.edit(ifaces=w["ifaces"])
    assert agent.call("iface.addr_put", iface="awg0", cidr="198.51.100.1/26") is False
    assert "198.51.100.1/26" in k.get()["ifaces"]["awg0"]["addrs"], "адрес, который уже в модели, не поставлен"


def test_addr_del_takes_the_second_address_out_of_the_model_and_the_interface(core_system, core_as):
    k = _start(core_system)
    agent = core_as("agent")
    agent.call("iface.addr_put", iface="awg0", cidr="198.51.100.1/26")
    assert agent.call("iface.addr_del", iface="awg0", cidr="198.51.100.1/26") is True
    assert agent.call("iface.addrs", iface="awg0") == ("192.0.2.1/24",)
    assert "198.51.100.1" not in mk.conf(core_system)
    assert "198.51.100.1/26" not in k.get()["ifaces"]["awg0"]["addrs"]
    assert agent.call("iface.addr_del", iface="awg0", cidr="198.51.100.1/26") is False


def test_an_address_change_of_an_interface_without_config_is_invalid(core_system, core_as):
    mk.Kernel(core_system).up("awg0")
    for op in ("iface.addr_put", "iface.addr_del"):
        err = core_as("agent").refused(op, iface="awg0", cidr="198.51.100.1/26")
        assert err.name == "invalid", err
    assert core_system.calls("ip") == []


# ── секция [Interface] файла — истина ───────────────────────────────────────
def _put_past(core_system, k, *, peers=(P1,)):
    """Конфиг положен мимо службы хоста (восстановление копии: другой ключ и порт) и поднят по нему."""
    core_system.file(CONF, mk.conf_text(priv_key=OTHER_PRIV, port=41111, peers=peers), 0o600)
    k.up("awg0", priv_key=OTHER_PRIV, port=41111,
         peers={pub: {"allowed": [ips], "psk": psk} for pub, psk, ips in peers})


def _holds_the_file_key(core_system, k, agent):
    text = mk.conf(core_system)
    assert (mk.values(text, "PrivateKey"), mk.values(text, "ListenPort")) == ([OTHER_PRIV], ["41111"]), \
        "файл переписан ключом и портом модели"
    live = k.get()["ifaces"]["awg0"]
    assert (live["priv"], live["port"]) == (OTHER_PRIV, 41111), "ядро получило ключ или порт модели"
    got = agent.call("iface.params", iface="awg0")
    assert (got.pub, got.port) == (mk.pub_of(OTHER_PRIV), 41111), "params отдаёт ключ модели, а не файла"
    assert agent.call("iface.image", iface="awg0").priv == OTHER_PRIV


def test_a_config_put_past_the_service_with_its_model_keeps_its_key_and_port_after_the_start(core_system,
                                                                                              core_env):
    k = _start(core_system)
    first, _agent = mk.start(core_env)                  # модель с ключом установки
    first.close()
    _put_past(core_system, k)
    new, agent = mk.start(core_env)
    try:
        _holds_the_file_key(core_system, k, agent)
        assert agent.call("iface.peer_put", iface="awg0", peer=mk.peer(2, "192.0.2.3/32")) is True
        _holds_the_file_key(core_system, k, agent)
        assert set(k.peers("awg0")) == {mk.key(1), mk.key(2)}
    finally:
        new.close()


def test_a_config_put_past_the_running_service_moves_its_section_into_the_model(core_system, core_as):
    k = _start(core_system)
    agent = core_as("agent")
    rev = agent.call("iface.conf_wait", iface="awg0", seen=None, seconds=1).rev
    _put_past(core_system, k)
    change = agent.call("iface.conf_wait", iface="awg0", seen=rev, seconds=WATCH_MAX)
    assert change.rev != rev and (change.foreign, change.known) == (True, True), \
        f"правка мимо службы хоста не видна агенту отметкой чужой правки: {change}"
    _holds_the_file_key(core_system, k, agent)
    assert agent.call("iface.peer_put", iface="awg0", peer=mk.peer(2, "192.0.2.3/32")) is True
    _holds_the_file_key(core_system, k, agent)


def test_without_a_model_a_put_config_becomes_the_model_whole_with_its_peers(core_system, core_env):
    """Модель снята (восстановление копии, возврат по снимку): пиры, заведённые после копии, не
    возвращаются, пиры положенного файла не пропадают."""
    k = _start(core_system, peers=(P1, P2))
    first, agent = mk.start(core_env)
    agent.call("iface.peer_put", iface="awg0", peer=mk.peer(3, "192.0.2.4/32"))
    first.close()
    p5 = (mk.key(5), None, "192.0.2.6/32")
    _put_past(core_system, k, peers=(P2, p5))
    mk.drop_models(core_system)
    new, agent = mk.start(core_env)
    try:
        img = agent.call("iface.image", iface="awg0")
        assert (img.priv, img.port, _pubs(img.peers)) == (OTHER_PRIV, 41111, sorted([mk.key(2), mk.key(5)])), img
        assert agent.call("iface.peer_put", iface="awg0", peer=mk.peer(6, "192.0.2.7/32")) is True
        text = mk.conf(core_system)
        assert mk.key(1) not in text and mk.key(3) not in text, "пир прежней модели вернулся в файл"
        assert set(k.peers("awg0")) == {mk.key(2), mk.key(5), mk.key(6)}
        _holds_the_file_key(core_system, k, agent)
    finally:
        new.close()
