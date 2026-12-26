"""`iface`: приём модели интерфейса сервера из конфига, написанного руками, читает его так, как его читает awg:
хвост строки `# …` — не значение, имена секций и ключей — без учёта регистра. Порт назван, но не читается, —
модели нет, файл не тронут; MTU вне пределов в модель не лёг — он в перечне того, что приём не взял.

Цена ошибки: `ListenPort = 51820 # …` прочитан «не задан» — первая же выдача устройства собирает файл без порта,
`awg syncconf` меняет порт интерфейса, и все пользователи отрезаны; секция `[peer]` в ином регистре не увидена —
первая запись убирает всех пиров из файла и ядра без строки в журнале; комментарий в значении параметра протокола —
он уходит в конфиги устройств, и они не подключаются; потерянный MTU не назван — администратору неоткуда узнать,
что пропало.
"""
from __future__ import annotations

from awgbot.core.iface import left, store

from tests5.core.iface import _make as mk
from tests5.kit.core import outcome

CONF = f"{mk.AWG_DIR}/awg0.conf"
P1 = (mk.key(1), mk.PSK, "192.0.2.2/32")


def _text(head: str = "", *, peers: str = "") -> str:
    """Конфиг сервера: ключ и адрес, затем строки `head` секции `[Interface]`, затем `peers`."""
    return f"[Interface]\nPrivateKey = {mk.SERVER_PRIV}\nAddress = 192.0.2.1/24\n{head}" + peers


def _model(text: str) -> store.Model:
    got, rejected = store.of_text(text)
    assert got is not None, "модели нет"
    assert rejected == 0, f"пиров не по правилу — {rejected}"
    return got


# ── разбор ───────────────────────────────────────────────────────────────────
def test_a_trailing_comment_is_not_part_of_the_port_or_the_mtu():
    got = _model(_text("ListenPort = 51820 # x\nMTU = 1380 # x\n"))
    assert (got.port, got.mtu) == (51820, 1380), got


def test_a_trailing_comment_is_not_part_of_a_protocol_value():
    got = _model(_text("Jc = 4 # x\nJmin = 40\n"))
    assert store.Opt("Jc", "4") in got.opts, f"комментарий ушёл в значение параметра: {got.opts}"


def test_sections_and_keys_in_another_case_are_read_as_awg_reads_them():
    text = _text("listenport = 51820\n",
                 peers=f"\n[peer]\npublickey = {mk.key(1)}\nallowedips = 192.0.2.2/32\n")
    got = _model(text)
    assert got.port == 51820, got
    assert [p.pub for p in got.peers] == [mk.key(1)], f"пир секции в ином регистре не прочитан: {got.peers}"
    assert not left.left_of(text, got), "свои ключи в ином регистре названы потерянными"


def test_a_trailing_comment_after_the_peer_key_keeps_the_peer():
    got = _model(_text("ListenPort = 51820\n",
                       peers=f"\n[Peer]\nPublicKey = {mk.key(1)} # x\nAllowedIPs = 192.0.2.2/32\n"))
    assert [p.pub for p in got.peers] == [mk.key(1)], got.peers


def test_a_port_that_is_named_but_not_read_leaves_no_model():
    for line in ("ListenPort = 51820x\n", "ListenPort = 70000\n", "ListenPort = -1\n"):
        assert store.of_text(_text(line)) == (None, 0), f"модель без порта из строки {line!r}"


def test_an_mtu_out_of_bounds_is_named_among_what_the_model_did_not_take():
    text = _text("ListenPort = 51820\nMTU = 100\n")
    got = _model(text)
    assert got.mtu is None, got
    assert left.left_of(text, got).keys == ("MTU",), "MTU вне пределов пропал без следа"


# ── приём и первая запись ────────────────────────────────────────────────────
def test_the_first_write_keeps_a_port_with_a_trailing_comment(core_system, core_as):
    mk.server(core_system, text=mk.conf_text(port=None, peers=(P1,), extra_iface="ListenPort = 40000 # x\n"))
    assert core_as("agent").call("iface.peer_put", iface="awg0", peer=mk.peer(2, "192.0.2.3/32")) is True
    assert mk.values(mk.conf(core_system), "ListenPort") == ["40000"], "первая запись сменила порт интерфейса"


def test_the_first_write_keeps_peers_of_a_section_in_another_case(core_system, core_as):
    body = mk.conf_text(peers=(P1,)).replace("[Peer]", "[peer]").replace("PublicKey", "publickey")
    mk.server(core_system, text=body)
    assert core_as("agent").call("iface.peer_put", iface="awg0", peer=mk.peer(2, "192.0.2.3/32")) is True
    text = mk.conf(core_system)
    assert mk.key(1) in text and mk.key(2) in text, f"первая запись убрала пира секции в ином регистре:\n{text}"


def test_a_port_that_is_not_read_leaves_no_model_and_the_file_untouched(core_system, core_as):
    mk.server(core_system, text=mk.conf_text(port=None, peers=(P1,), extra_iface="ListenPort = 40000x\n"))
    before = core_system.read(CONF)
    err = core_as("agent").refused("iface.peer_put", iface="awg0", peer=mk.peer(2, "192.0.2.3/32"))
    outcome.assert_refusal(err, "failed", "read")
    assert core_system.read(CONF) == before, "файл с непрочитанным портом переписан"


def test_the_record_of_the_acceptance_names_an_mtu_out_of_bounds(core_system, core_as):
    mk.server(core_system, text=mk.conf_text(peers=(P1,), extra_iface="MTU = 100\n"))
    agent = core_as("agent")
    agent.call("iface.addrs", iface="awg0")
    got = agent.call("iface.conf_wait", iface="awg0", seen=None, seconds=1).left
    assert got is not None and "MTU" in got.keys, f"приём не назвал MTU вне пределов: {got}"
