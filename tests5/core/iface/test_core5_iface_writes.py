"""`iface`: отказы записи модели и конфига, отказ `ip` при правке адреса, `rebuild` поверх ручных
строк, слежение под корнем хоста.

Запись интерфейса сервера — модель, затем файл, затем ядро: модель не записалась — файл и ядро
не тронуты; файл не записался — модель возвращена. Отказ программы `ip` при `addr_put` — не
отказ операции: модель и файл уже такие, какими их просили, адрес встанет при перезапуске
интерфейса. `rebuild` отвечает, вернулся ли хоть один пир, а файл после него — целиком из модели
и тогда, когда возвращать было нечего.

Цена ошибки: модель, оставшаяся новой после отказа записи файла, — следующая пересборка ставит
пир, которого агент считает неустановленным; `addr_put`, ответивший отказом при изменённом
файле, — повтор упирается в тот же отказ, а второй адрес уже в конфиге; `rebuild`, ответивший
«вернул» на одной лишь пересборке, — агент поднимает событие о возвращённом устройстве, которого
никто не стирал; `PostUp`, переживший `rebuild`, — исполнится от root при перезапуске.
"""
from __future__ import annotations

import logging

from awgbot.core.iface.model import WATCH_MAX

from tests5.core.iface import _make as mk
from tests5.kit.core import outcome

CONF = f"{mk.AWG_DIR}/awg0.conf"
MODEL = f"{mk.CORE_STATE}/iface/awg0.json"
P1 = (mk.key(1), mk.PSK, "192.0.2.2/32")


def _started(core_system, core_as):
    k = mk.server(core_system, text=mk.conf_text(peers=(P1,)))
    agent = core_as("agent")
    agent.call("iface.heads")                            # старт: модель принята, файл — из неё
    return k, agent


def _model_pubs(system, agent):
    return sorted(p.pub for p in mk.model(system, agent).peers)


# ── отказ записи ─────────────────────────────────────────────────────────────
def test_a_model_that_cannot_be_written_leaves_the_file_and_the_kernel(core_system, core_as):
    k, agent = _started(core_system, core_as)
    before, live = core_system.read(CONF), k.peers("awg0")
    staged = mk.stop_writes(core_system, MODEL)
    err = agent.refused("iface.peer_put", iface="awg0", peer=mk.peer(2, "192.0.2.3/32"))
    outcome.assert_refusal(err, "failed", "write", path=MODEL)
    assert core_system.read(CONF) == before and k.peers("awg0") == live
    core_system.remove(staged)
    assert _model_pubs(core_system, agent) == [mk.key(1)], "модель изменилась при отказе её записи"


def test_a_config_that_cannot_be_written_puts_the_model_back(core_system, core_as):
    k, agent = _started(core_system, core_as)
    before, live = core_system.read(CONF), k.peers("awg0")
    staged = mk.stop_writes(core_system, CONF)
    err = agent.refused("iface.peer_put", iface="awg0", peer=mk.peer(2, "192.0.2.3/32"))
    outcome.assert_refusal(err, "failed", "write", path=CONF)
    assert core_system.read(CONF) == before and k.peers("awg0") == live
    core_system.remove(staged)
    assert _model_pubs(core_system, agent) == [mk.key(1)], "модель осталась новой при отказе записи конфига"
    assert agent.call("iface.peer_put", iface="awg0", peer=mk.peer(2, "192.0.2.3/32")) is True, \
        "после отказа записи повтор не прошёл"


# ── addr_put при отказе ip ───────────────────────────────────────────────────
def test_addr_put_whose_ip_refuses_is_not_a_refusal_and_the_model_and_file_are_changed(core_system, core_as):
    k, agent = _started(core_system, core_as)
    k.fail("ip", code=2, err="RTNETLINK answers: Operation not permitted\n")
    assert agent.call("iface.addr_put", iface="awg0", cidr="198.51.100.1/26") is True
    assert agent.call("iface.addrs", iface="awg0") == ("192.0.2.1/24", "198.51.100.1/26")
    assert mk.values(mk.conf(core_system), "Address") == ["192.0.2.1/24", "198.51.100.1/26"]
    assert "198.51.100.1/26" not in k.get()["ifaces"]["awg0"]["addrs"]


# ── rebuild поверх ручных строк ──────────────────────────────────────────────
def test_rebuild_with_nothing_to_return_still_takes_hand_lines_out_and_answers_false(core_system, core_as):
    k, agent = _started(core_system, core_as)
    core_system.file(CONF, mk.conf(core_system).replace("[Interface]\n", "[Interface]\nPostUp = touch /x\n", 1),
                     0o600)
    assert agent.call("iface.rebuild", iface="awg0", back=(mk.peer(1, "192.0.2.2/32"),)) is False
    assert "PostUp" not in mk.conf(core_system), "rebuild оставил строку, дописанную руками"
    assert mk.key(1) in k.peers("awg0") and k.quick() == []


def test_rebuild_of_a_peer_erased_from_the_file_only_answers_true(core_system, core_as):
    """Пир есть в модели и в ядре, а из файла его стёрли — он вернулся в файл."""
    k, agent = _started(core_system, core_as)
    core_system.file(CONF, mk.conf_text(), 0o600)
    assert agent.call("iface.rebuild", iface="awg0", back=(mk.peer(1, "192.0.2.2/32"),)) is True
    assert mk.key(1) in mk.conf(core_system) and mk.key(1) in k.peers("awg0")


def test_rebuild_of_a_peer_missing_from_the_kernel_only_answers_true(core_system, core_as):
    k, agent = _started(core_system, core_as)
    w = k.get()
    w["ifaces"]["awg0"]["peers"].pop(mk.key(1))
    k.edit(ifaces=w["ifaces"])
    before = core_system.read(CONF)
    assert agent.call("iface.rebuild", iface="awg0", back=(mk.peer(1, "192.0.2.2/32"),)) is True
    assert mk.key(1) in k.peers("awg0") and core_system.read(CONF) == before


# ── слежение под корнем хоста ────────────────────────────────────────────────
def test_the_wait_watches_the_config_directory_under_the_host_root(core_system, core_as, caplog):
    """Наблюдение ставится на каталог конфигов под корнем хоста — как в бою: без запасного пути
    сверки отметок (на Linux — событием ядра)."""
    _k, agent = _started(core_system, core_as)
    rev = agent.call("iface.conf_wait", iface="awg0", seen=None, seconds=1).rev
    with caplog.at_level(logging.WARNING, logger="awgbot.core"):
        core_system.file(CONF, mk.conf(core_system) + "\n# правка\n", 0o600)
        got = agent.call("iface.conf_wait", iface="awg0", seen=rev, seconds=WATCH_MAX)
    assert got.rev != rev and (got.foreign, got.known) == (True, True), got
    assert not [r for r in caplog.records if "без inotify" in r.getMessage()], caplog.text
