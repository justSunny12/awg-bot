"""`iface`: приём модели интерфейса сервера из файла сохраняет принятый файл и называет, что модель не взяла.

Принятый файл — байт в байт в каталоге состояния службы хоста (0600 в 0700), не в каталоге AWG, раз на приём;
повторный приём (модель сняли), которому есть что выбросить, — перезапись и новая отметка; приём собранного файла
прежние файл и запись не трогает. Что модель не взяла — имена ключей `[Interface]` и `[Peer]`, число
строк-комментариев и пиров не по правилу, без значений: строкой журнала и записью приёма в каждом ответе
`conf_wait`; запись — только после записи модели: до неё оба файла лежат под временными именами, и отказ записи
модели не оставляет второй отметки ни в процессе, ни после перезапуска службы хоста. Прежний файл не записался —
модели нет, конфиг не тронут, приём повторяется. Снятый интерфейс уносит прежний файл и временные имена. Собранный файл несёт шапку; шапка и закомментированный параметр
протокола модели — не выброшенное, и сверка «файл = модель» шапку правкой не считает.

Цена ошибки: `PostUp` с маскарадом и пересылкой исчезает молча — после перезагрузки у пользователей нет
интернета, и администратору неоткуда взять прежние строки; значение ключа или команды в журнале или в событии —
секрет в чате и в журнале; сохранение на каждом чтении затирает прежний файл ручной правкой; прежний файл в
каталоге конфигов AWG — лишний «туннель» в наборе; шапка, которую сверка считает правкой, — пересборка и
событие о приёме на каждом старте; приём собранного файла после возврата по снимку, затёрший прежний, — оригинал
с хуками потерян; прежний файл с закрытым ключом снятого интерфейса — секрет, лежащий без хозяина.
"""
from __future__ import annotations

import base64
import json
import logging
import os

from awgbot.core.iface import left, store
from awgbot.core.iface.prev import NEXT, Lost, Prev

from tests5.kit.core import outcome
from tests5.core.iface import _make as mk

CONF = f"{mk.AWG_DIR}/awg0.conf"
PREV = f"{mk.CORE_STATE}/iface-prev/awg0.conf"
MODEL = f"{mk.CORE_STATE}/iface/awg0.json"
P1 = (mk.key(1), mk.PSK, "192.0.2.2/32")
HOOK = "iptables -t nat -A POSTROUTING -o DUMMYeth -j MASQUERADE"
EXTRA = (f"PostUp = {HOOK}\nTable = 4242\nDNS = 192.0.2.53\nPostDown = {HOOK}-down\n"
         "# заметка человека о маскараде\n")
VALUES = (HOOK, "4242", "192.0.2.53", "заметка человека")
RECORD = f"{mk.CORE_STATE}/iface-prev/awg0.json"
# пир не по правилу (два адреса) с ключами `[Peer]` вне модели
ODD_PEER = (f"[Peer]\nPublicKey = {mk.key(3)}\nAllowedIPs = 192.0.2.4/32, 192.0.2.5/32\n"
            "Endpoint = 203.0.113.5:51820\nPersistentKeepalive = 25\n")


def _served(core_system, extra_iface=EXTRA, extra="# хвост файла\n"):
    body = mk.conf_text(peers=(P1,), extra_iface=extra_iface, extra=extra)
    mk.server(core_system, text=body)
    return body


def _left(agent, *, accept: bool = True):
    if accept:
        agent.call("iface.addrs", iface="awg0")               # приём — первой операцией агента над именем
    return agent.call("iface.conf_wait", iface="awg0", seen=None, seconds=1).left


def test_the_accepted_file_lies_byte_for_byte_root_only_in_the_state_directory(core_system, core_as):
    body = _served(core_system)
    before = sorted(os.listdir(core_system.path(mk.AWG_DIR)))
    core_as("agent").call("iface.addrs", iface="awg0")
    assert core_system.read(PREV) == body.encode(), "сохранён не принятый файл"
    assert core_system.mode(PREV) & 0o077 == 0, "прежний файл с закрытым ключом открыт группе или всем"
    assert os.stat(os.path.dirname(core_system.path(PREV))).st_mode & 0o077 == 0, "каталог прежних файлов открыт"
    assert sorted(os.listdir(core_system.path(mk.AWG_DIR))) == before, "приём положил файл в каталог конфигов AWG"
    assert core_system.read(CONF) == body.encode(), "приём переписал конфиг"


def test_conf_wait_names_the_keys_left_out_and_the_comments_without_values(core_system, core_as):
    _served(core_system)
    got = _left(core_as("agent"))
    assert got is not None, "о строках вне модели conf_wait не говорит"
    assert got.keys == ("PostUp", "Table", "DNS", "PostDown"), got
    assert got.comments == 2, "закомментированный параметр модели или хвост файла посчитаны не так"
    assert got.path.endswith("/iface-prev/awg0.conf") and not got.path.startswith(mk.AWG_DIR), got.path
    assert not any(v in repr(got) for v in VALUES), f"в записи приёма значения строк: {got}"


def test_the_journal_line_names_keys_and_never_values(core_system, core_as, caplog):
    _served(core_system)
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        core_as("agent").call("iface.addrs", iface="awg0")
    said = [r.getMessage() for r in caplog.records if "PostUp" in r.getMessage()]
    assert said, "строки журнала о выброшенном нет"
    assert "PostDown" in said[0] and "iface-prev" in said[0]
    assert not any(v in r.getMessage() for r in caplog.records for v in (*VALUES, mk.SERVER_PRIV)), \
        "значение строки конфига ушло в журнал"


def test_later_reads_and_writes_keep_the_first_accepted_file_and_its_stamp(core_system, core_as):
    body = _served(core_system)
    agent = core_as("agent")
    stamp = _left(agent).stamp
    core_system.file(CONF, mk.conf(core_system).replace("[Interface]\n", "[Interface]\nPreUp = DUMMY-later\n", 1),
                     0o600)
    agent.call("iface.params", iface="awg0")
    agent.call("iface.peer_put", iface="awg0", peer=mk.peer(2, "192.0.2.3/32"))
    agent.call("iface.addrs", iface="awg0")
    assert core_system.read(PREV) == body.encode(), "прежний файл переписан чтением или записью после приёма"
    got = _left(agent)
    assert got.stamp == stamp and "PreUp" not in got.keys, "запись приёма сменилась без приёма"


def test_a_new_accept_overwrites_the_file_and_takes_a_new_stamp(core_system, core_as):
    _served(core_system)
    agent = core_as("agent")
    first = _left(agent)
    second_body = mk.conf_text(peers=(P1,), extra_iface="SaveConfig = true\n")
    core_system.file(CONF, second_body, 0o600)
    core_system.remove(MODEL)                                   # модель сняли (восстановление копии)
    agent.call("iface.addrs", iface="awg0")
    got = _left(agent)
    assert core_system.read(PREV) == second_body.encode(), "повторный приём не перезаписал прежний файл"
    assert got is not None and got.keys == ("SaveConfig",) and got.comments == 0
    assert got.stamp != first.stamp, "повторный приём — та же отметка: агент о нём промолчит"


def test_the_record_outlives_a_restart_of_the_host_service(core_system, core_as, core_env):
    _served(core_system)
    stamp = _left(core_as("agent")).stamp
    lazy, caller = mk.start(core_env)
    try:
        got = _left(caller, accept=False)
    finally:
        lazy.close()
    assert got is not None and got.stamp == stamp, "после перезапуска службы хоста приём выглядит новым или пропал"


def test_a_file_built_from_the_model_leaves_nothing_out_and_saves_nothing(core_system, core_as):
    """Собранный файл (шапка, закомментированный `I1` модели), принятый снова, — выброшенного нет."""
    _served(core_system, extra_iface="", extra="")
    agent = core_as("agent")
    agent.call("iface.peer_put", iface="awg0", peer=mk.peer(2, "192.0.2.3/32"))
    core_system.remove(MODEL)
    agent.call("iface.addrs", iface="awg0")
    assert _left(agent) is None, "своя шапка или параметр модели названы выброшенными"
    assert not core_system.exists(PREV), "приём, которому нечего выбросить, сохранил собранный файл"


def test_a_built_file_accepted_again_keeps_the_original_and_its_record(core_system, core_as):
    """Хуки → приём → модель сняли (возврат по снимку) → приём собранного файла: оригинал с хуками и отметка — те же."""
    body = _served(core_system)
    agent = core_as("agent")
    first = _left(agent)
    agent.call("iface.peer_put", iface="awg0", peer=mk.peer(2, "192.0.2.3/32"))   # файл собран из модели
    record = core_system.read(RECORD)
    core_system.remove(MODEL)
    agent.call("iface.addrs", iface="awg0")
    assert core_system.read(PREV) == body.encode(), "собранный файл затёр прежний оригинал"
    assert core_system.read(RECORD) == record, "запись приёма переписана приёмом без выброшенного"
    got = _left(agent)
    assert got == first and core_system.read(got.path) == body.encode(), "путь из записи не ведёт к оригиналу"


def test_peers_off_the_rule_and_peer_keys_are_named_without_values(core_system, core_as, caplog):
    _served(core_system, extra_iface="", extra=ODD_PEER)
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        got = _left(core_as("agent"))
    assert got is not None and got.keys == () and got.comments == 0
    assert (got.peers, got.peer_keys) == (1, ("Endpoint", "PersistentKeepalive")), got
    said = [r.getMessage() for r in caplog.records if "Endpoint" in r.getMessage()]
    assert said, "ключи [Peer] вне модели не названы в журнале"
    assert not any("203.0.113.5" in r.getMessage() or mk.key(3) in r.getMessage() for r in caplog.records)
    assert "203.0.113.5" not in repr(got) and mk.key(3) not in repr(got)


def test_a_previous_file_that_cannot_be_written_leaves_no_model_and_the_config(core_system, core_as, monkeypatch):
    body = _served(core_system)
    agent = core_as("agent")
    staged = mk.stop_writes(core_system, PREV + NEXT, monkeypatch)
    outcome.assert_refusal(agent.refused("iface.addrs", iface="awg0"), "failed", "write", path=PREV + NEXT)
    assert not core_system.exists(MODEL), "модель принята без сохранённого прежнего файла"
    assert core_system.read(CONF) == body.encode(), "отказ записи тронул конфиг"
    core_system.remove(staged)
    got = _left(agent)
    assert got is not None and core_system.read(PREV) == body.encode(), "после починки приём не повторился"
    assert core_system.exists(MODEL)


def test_a_model_that_cannot_be_written_gives_no_record_until_the_accept_succeeds(core_system, core_as,
                                                                                   monkeypatch):
    """Прежний файл и запись легли, модель — нет: до удачного приёма `conf_wait` записи не отдаёт (иначе две
    отметки на один приём — два события агента)."""
    _served(core_system)
    agent = core_as("agent")
    staged = mk.stop_writes(core_system, MODEL, monkeypatch)
    outcome.assert_refusal(agent.refused("iface.addrs", iface="awg0"), "failed", "write", path=MODEL)
    assert _left(agent, accept=False) is None, "запись приёма отдана до записи модели"
    core_system.remove(staged)
    got = _left(agent)
    assert got is not None and _left(agent, accept=False) == got


def test_a_model_not_written_and_a_restart_give_no_second_word(core_system, core_as, core_env, monkeypatch):
    """Файлы приёма легли, модель — нет, служба хоста перезапущена: на своих именах записи нет, и приём, повторённый
    новым процессом, — единственная отметка."""
    _served(core_system)
    staged = mk.stop_writes(core_system, MODEL, monkeypatch)
    outcome.assert_refusal(core_as("agent").refused("iface.addrs", iface="awg0"), "failed", "write", path=MODEL)
    assert not core_system.exists(PREV) and not core_system.exists(RECORD), "приём встал на место без модели"
    lazy, caller = mk.start(core_env)
    try:
        assert _left(caller, accept=False) is None, "после перезапуска неудавшийся приём выглядит состоявшимся"
        core_system.remove(staged)
        got = _left(caller)
        assert got is not None and _left(caller, accept=False) == got
    finally:
        lazy.close()
    assert not core_system.exists(PREV + NEXT) and not core_system.exists(RECORD + NEXT)


def test_a_model_not_written_keeps_the_previous_accept_and_its_stamp(core_system, core_as, core_env, monkeypatch):
    body = _served(core_system)
    agent = core_as("agent")
    first = _left(agent)
    record = core_system.read(RECORD)
    core_system.file(CONF, mk.conf_text(peers=(P1,), extra_iface="SaveConfig = true\n"), 0o600)
    core_system.remove(MODEL)
    staged = mk.stop_writes(core_system, MODEL, monkeypatch)
    outcome.assert_refusal(agent.refused("iface.addrs", iface="awg0"), "failed", "write", path=MODEL)
    assert core_system.read(PREV) == body.encode() and core_system.read(RECORD) == record, "прежний приём затёрт"
    lazy, caller = mk.start(core_env)
    try:
        assert _left(caller, accept=False) == first, "после перезапуска — не прежняя отметка"
        core_system.remove(staged)
        got = _left(caller)
    finally:
        lazy.close()
    assert got is not None and got.stamp != first.stamp and got.keys == ("SaveConfig",)


def test_a_break_between_the_model_and_the_move_gives_one_word_after_a_restart(core_system, core_as, core_env,
                                                                              monkeypatch):
    """Модель записана, служба хоста оборвана до переноса файлов приёма на свои имена: новый процесс ставит их на
    места первым чтением записи — агент слышит о приёме один раз, отметкой этого приёма."""
    _served(core_system)
    monkeypatch.setattr(Prev, "hold", lambda self, iface, left: None)       # обрыв: `hold` не дошёл
    core_as("agent").call("iface.addrs", iface="awg0")
    monkeypatch.undo()
    assert core_system.exists(MODEL) and core_system.exists(RECORD + NEXT) and not core_system.exists(RECORD)
    stamp = json.loads(core_system.read(RECORD + NEXT))["stamp"]
    lazy, caller = mk.start(core_env)
    try:
        got = _left(caller, accept=False)
        again = _left(caller, accept=False)
    finally:
        lazy.close()
    assert got is not None and got.stamp == stamp and again == got, "приём, модель которого записана, пропал"
    assert core_system.exists(PREV) and core_system.exists(RECORD)
    assert not core_system.exists(PREV + NEXT) and not core_system.exists(RECORD + NEXT)


def test_an_accept_with_nothing_left_out_takes_the_temporaries_of_a_failed_one_away(core_system, core_as, core_env,
                                                                                    monkeypatch):
    """Приём не записал модель (временные легли), затем файл сменился собранным и принят без выброшенного: временные
    прежнего приёма убраны — иначе после записи модели они встали бы на свои имена чужим приёмом."""
    _served(core_system)
    agent = core_as("agent")
    staged = mk.stop_writes(core_system, MODEL, monkeypatch)
    outcome.assert_refusal(agent.refused("iface.addrs", iface="awg0"), "failed", "write", path=MODEL)
    core_system.remove(staged)
    core_system.file(CONF, mk.conf_text(peers=(P1,)), 0o600)
    assert _left(agent) is None
    assert not core_system.exists(PREV + NEXT) and not core_system.exists(RECORD + NEXT)
    lazy, caller = mk.start(core_env)
    try:
        assert _left(caller, accept=False) is None, "временные неудавшегося приёма встали на свои имена"
    finally:
        lazy.close()
    assert not core_system.exists(PREV) and not core_system.exists(RECORD)


def test_files_that_did_not_take_their_names_give_no_stamp_and_a_line(core_system, core_as, caplog):
    """Модель записана, а запись приёма на своё имя не встала: агенту отметки нет (на имени — не этот приём), журнал
    говорит, где файлы."""
    _served(core_system)
    core_system.dir(RECORD, 0o700)                              # на месте имени записи — каталог: перенос откажет
    with caplog.at_level(logging.WARNING, logger="awgbot.core"):
        got = _left(core_as("agent"))
    assert got is None, "отметка приёма, запись которого не встала на место"
    assert core_system.exists(MODEL) and core_system.exists(RECORD + NEXT)
    assert any(mk.CORE_STATE in r.getMessage() and "awg0" in r.getMessage() for r in caplog.records
               if r.levelno == logging.WARNING), "журнал не сказал, где файлы приёма"


def test_retire_takes_the_files_under_their_temporary_names_away(core_system, core_as, monkeypatch):
    _served(core_system)
    agent = core_as("agent")
    staged = mk.stop_writes(core_system, MODEL, monkeypatch)
    outcome.assert_refusal(agent.refused("iface.addrs", iface="awg0"), "failed", "write", path=MODEL)
    assert core_system.exists(PREV + NEXT), "предусловие: принятый файл лежит под временным именем"
    core_system.remove(staged)
    agent.call("iface.retire", iface="awg0")
    assert not core_system.exists(PREV + NEXT) and not core_system.exists(RECORD + NEXT), "временные имена остались"


def test_retire_takes_the_saved_file_with_its_private_key_away(core_system, core_as):
    _served(core_system)
    agent = core_as("agent")
    assert _left(agent) is not None
    agent.call("iface.retire", iface="awg0")
    assert not core_system.exists(PREV) and not core_system.exists(RECORD), "прежний файл снятого интерфейса остался"
    assert core_system.exists(CONF + ".old")


def test_the_header_is_part_of_the_built_file_not_a_hand_edit(core_system, core_as):
    _served(core_system)
    agent = core_as("agent")
    agent.call("iface.peer_put", iface="awg0", peer=mk.peer(2, "192.0.2.3/32"))
    text = mk.conf(core_system)
    assert text.startswith("#") and text.index("[Interface]") > 0, "собранный файл без шапки"
    rev = agent.call("iface.conf_wait", iface="awg0", seen=None, seconds=1).rev
    ino = os.stat(core_system.path(CONF)).st_ino
    assert agent.call("iface.peer_put", iface="awg0", peer=mk.peer(2, "192.0.2.3/32")) is False
    agent.call("iface.restart", iface="awg0")
    assert os.stat(core_system.path(CONF)).st_ino == ino, "файл, равный модели с шапкой, пересобран"
    got = agent.call("iface.conf_wait", iface="awg0", seen=rev, seconds=1)
    assert got.rev == rev and not got.foreign, "шапка выглядит правкой мимо службы хоста"


def _key(fill: int) -> str:
    return base64.b64encode(bytes([fill]) * 32).decode()


def test_the_list_is_names_by_shape_in_file_order_and_the_model_round_trips():
    model = store.Model(priv=_key(0xAB), addrs=("192.0.2.1/24",), port=40000, mtu=1420,
                        opts=(store.Opt("Jc", "4"), store.Opt("I1", "<b 0x01>", commented=True)), peers=())
    built = store.render(model)
    assert store.of_text(built) == (model, 0), "собранный файл с шапкой не даёт ту же модель"
    assert not left.left_of(built, model)
    text = built.replace("[Interface]\n", f"[Interface]\npostup = x\nDNS = y\nDNS = z\n{_key(0x77)[:-1]}=\n"
                                          "Some Thing = v\n# I1 = другая\n", 1)
    text += f"[Peer]\nPublicKey = {_key(0x11)}\nAllowedIPs = 192.0.2.2/32\nEndpoint = x\nendpoint = y\n"
    got, rejected = store.of_text(text)
    assert got is not None
    assert left.left_of(text, got, rejected) == Lost(keys=("postup", "DNS"), comments=1, peer_keys=("Endpoint",
                                                                                                     "endpoint")), \
        "имя не по форме, повтор или регистр — не так"
