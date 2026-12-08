"""Шаг слияния восстанавливаемой копии у интерфейсов: конфиг основного интерфейса на другой линии — секция
`[Interface]` конфига основного интерфейса копии под живым именем, пиры — записи результата на нём по
правилу модели службы хоста; окно переезда копии — так же под своим именем.

Цена ошибки: пир не вставшей или снятой записи копии остаётся в конфиге (чужой доступ или карантин после
старта), у перенесённого шлюза пира нет, ключ и адрес сервера — не те, что знают устройства копии.
"""
from __future__ import annotations

import logging
from collections import Counter
from typing import cast

import pytest
import yaml

from awgbot.agent.kernel.conf import place
from awgbot.agent.kernel.merging import MergeError
from awgbot.agent.peers.model import AWG_INTERFACE
from awgbot.core.iface import conf as core_conf
from tests5.fixtures.restore420 import scenarios as S
from tests5.service.backups import _corpus as C

HEAD = "[Interface]\nPrivateKey = DUMMY\nAddress = 10.8.1.1/24\nListenPort = 51820\n# copy"
STALE = "[Peer]\nPublicKey = " + S.key(99) + "\nAllowedIPs = 10.8.1.99/32\n"
FILES = {"awg/awg0.conf": (HEAD + "\n\n" + STALE).encode()}
MAIN = "SELECT public_key, address FROM devices WHERE iface IN ('awg0', '') ORDER BY id"
# копия со строкой `main` «awg9»: основной копии — она, его конфиг лежит в копии
AWG9 = {"awg/awg9.conf": FILES["awg/awg0.conf"]}


def test_the_main_config_is_the_copy_header_with_the_peers_of_the_result(tmp_path):
    got = C.merge(tmp_path, S.by_name("clean_device"), files=FILES)
    text = got.m.files["awg/awg0.conf"].decode()
    head, blocks = core_conf.split(text)
    assert head == HEAD
    peers = core_conf.peers_of(blocks)
    want = C.rows(got.result, ("devices",), MAIN)
    assert [(p.pub, tuple(p.ips)) for p in peers] == [(k, (f"{a}/32",)) for k, a in want]
    assert S.key(99) not in text and S.key(11) in text
    assert all(core_conf.block_value(b, "PresharedKey") for b in blocks)


def test_on_the_same_line_and_without_the_copy_config_the_live_file_stays(tmp_path):
    same = C.merge(tmp_path / "same", S.by_name("same_same"), files=FILES)
    assert "awg/awg0.conf" not in same.m.files
    bare = C.merge(tmp_path / "bare", S.by_name("clean_same"))
    assert "awg/awg0.conf" not in bare.m.files


def test_on_the_other_line_the_main_rows_go_and_the_config_is_by_the_live_setting(tmp_path):
    """Строки `main` — и копии, и живой — уходят: основной этого хоста называет живая настройка."""
    def rows(copy, live):
        C.write(copy, "INSERT INTO peer_iface VALUES ('awg9', 'main', '10.8.9', '2026-01-01')")
        C.write(live, "INSERT INTO peer_iface VALUES ('awg7', 'main', '10.8.7', '2026-11-18')")
    got = C.merge(tmp_path, S.by_name("clean_same"), before=rows, files=AWG9)
    assert C.rows(got.result, ("peer_iface",), "SELECT name FROM peer_iface WHERE role = 'main'") == []
    assert [n for n in got.m.files if n.startswith("awg/")] == ["awg/awg0.conf"]


def test_without_the_live_base_a_main_row_of_the_copy_under_another_name_goes(tmp_path):
    def row(copy, live):
        C.write(copy, "INSERT INTO peer_iface VALUES ('awg9', 'main', '10.8.9', '2026-01-01')")
    got = C.merge(tmp_path, S.by_name("unreadable_same"), before=row, files=AWG9)
    assert C.rows(got.result, ("peer_iface",), "SELECT name FROM peer_iface WHERE role = 'main'") == []
    assert [n for n in got.m.files if n.startswith("awg/")] == ["awg/awg0.conf"]
    assert core_conf.split(got.m.files["awg/awg0.conf"].decode())[0] == HEAD


def _settings(iface: str):
    name, inner = place(AWG_INTERFACE)
    doc: dict[str, object] = {}
    cur = doc
    *head, last = inner.split(".")
    for seg in head:
        cur = cast(dict[str, object], cur.setdefault(seg, {}))
    cur[last] = iface
    return name, yaml.safe_dump(doc).encode()


def test_the_main_config_of_the_copy_on_awg0_goes_under_the_live_name_awg1(tmp_path):
    name, live_doc = _settings("awg1")

    def live(etc):
        (etc / name).parent.mkdir(parents=True, exist_ok=True)
        (etc / name).write_bytes(live_doc)
    got = C.merge(tmp_path, S.by_name("clean_same"), files=FILES, etc=live)
    assert "awg/awg0.conf" not in got.m.files
    text = got.m.files["awg/awg1.conf"].decode()
    head, blocks = core_conf.split(text)
    assert head == HEAD
    want = C.rows(got.result, ("devices",),
                  "SELECT public_key FROM devices WHERE iface IN ('awg0', 'awg1', '') ORDER BY id")
    assert [p.pub for p in core_conf.peers_of(blocks)] == [k for (k,) in want]


def test_a_record_of_a_420_style_copy_on_its_main_awg0_is_a_peer_of_the_live_main_awg1(tmp_path):
    """Копия без строки `main` (вид баз 4.2.x): запись с именем основного копии по её настройке стоит на
    основном — при другом живом имени она пир живого основного, а не пропавшая из него."""
    name, live_doc = _settings("awg1")

    def live(etc):
        (etc / name).parent.mkdir(parents=True, exist_ok=True)
        (etc / name).write_bytes(live_doc)

    def on_awg0(copy, live_db):
        C.write(copy, "UPDATE devices SET iface = 'awg0' WHERE id = 3")
    got = C.merge(tmp_path, S.by_name("clean_same"), before=on_awg0, files=FILES, etc=live)
    named = C.rows(got.result, ("devices",), "SELECT public_key FROM devices WHERE iface = 'awg0' ORDER BY id")
    assert named, "в результате нет записи на основном копии — проверять нечего"
    peers = [p.pub for p in core_conf.peers_of(core_conf.split(got.m.files["awg/awg1.conf"].decode())[1])]
    assert all(k in peers for (k,) in named), peers
    want = C.rows(got.result, ("devices",), "SELECT public_key FROM devices WHERE iface IN ('awg0', 'awg1', '') "
                  "ORDER BY id")
    assert peers == [k for (k,) in want]


def test_the_main_of_the_copy_is_its_main_row_while_its_settings_lag(tmp_path):
    """Копия 5.0 снята между транзакцией финала переезда и записью настроек: настройка копии ещё называет прежний
    «awg0», строка `main` — «awg5». Основной копии — по строке; записи, оставшиеся на прежнем «awg0», пирами
    живого основного «awg1» не становятся — только записи с пустым именем."""
    head5 = "[Interface]\nPrivateKey = DUMMY\nAddress = 10.8.5.1/24\n# promoted"

    def promoted(copy, live):
        C.write(copy, "INSERT INTO peer_iface VALUES ('awg5', 'main', '10.8.5', '2026-11-01')")
        C.write(copy, "INSERT INTO peer_iface VALUES ('awg0', 'old', '10.8.1', '2026-11-01')")
        C.write(copy, "UPDATE devices SET iface = 'awg0' WHERE id = 3")
        C.write(copy, "UPDATE devices SET iface = '' WHERE id = 4")
    files = dict(FILES, **{"awg/awg5.conf": (head5 + "\n\n" + STALE).encode()})
    name, live_doc = _settings("awg1")

    def live(etc):
        (etc / name).parent.mkdir(parents=True, exist_ok=True)
        (etc / name).write_bytes(live_doc)
    got = C.merge(tmp_path, S.by_name("clean_same"), before=promoted, files=files, etc=live)
    head, blocks = core_conf.split(got.m.files["awg/awg1.conf"].decode())
    assert head == head5, "основной копии взят по её отставшей настройке"
    left = C.rows(got.result, ("devices",), "SELECT public_key FROM devices WHERE iface = 'awg0'")
    want = C.rows(got.result, ("devices",), "SELECT public_key FROM devices WHERE iface = '' ORDER BY id")
    peers = [p.pub for p in core_conf.peers_of(blocks)]
    assert left and want, (left, want)
    assert peers == [k for (k,) in want], "запись, оставшаяся на прежнем основном копии, стала пиром живого"


def test_the_main_config_is_taken_by_the_name_in_the_settings_of_the_copy(tmp_path):
    name, copy_doc = _settings("awg5")
    files = {name: copy_doc, "awg/awg5.conf": FILES["awg/awg0.conf"],
             "awg/awg0.conf": b"[Interface]\nPrivateKey = DUMMY\n# not the main of the copy\n"}
    got = C.merge(tmp_path, S.by_name("clean_same"), files=files)
    assert core_conf.split(got.m.files["awg/awg0.conf"].decode())[0] == HEAD
    assert "awg/awg5.conf" not in got.m.files


def test_the_window_config_comes_from_the_copy_with_the_records_on_it(tmp_path):
    def window(copy, live):
        C.write(copy, "INSERT INTO peer_iface VALUES ('awg1', 'moving', '10.8.2', '2026-11-01')")
        C.write(copy, "UPDATE devices SET iface = 'awg1' WHERE id = 3")
    head1 = "[Interface]\nPrivateKey = DUMMY\nAddress = 10.8.2.1/24\n# window"
    files = dict(FILES, **{"awg/awg1.conf": (head1 + "\n\n" + STALE).encode()})
    got = C.merge(tmp_path, S.by_name("clean_same"), before=window, files=files)
    head, blocks = core_conf.split(got.m.files["awg/awg1.conf"].decode())
    assert head == head1
    want = C.rows(got.result, ("devices",), "SELECT public_key FROM devices WHERE iface = 'awg1' ORDER BY id")
    assert want and [p.pub for p in core_conf.peers_of(blocks)] == [k for (k,) in want]
    assert want[0][0] not in got.m.files["awg/awg0.conf"].decode()
    bare = C.merge(tmp_path / "bare", S.by_name("clean_same"), before=window, files=FILES)
    assert "awg/awg1.conf" not in bare.m.files


def test_a_copy_config_not_in_utf8_fails_the_merge(tmp_path):
    with pytest.raises(MergeError):
        C.merge(tmp_path, S.by_name("clean_same"), files={"awg/awg0.conf": b"[Interface]\n\xff\xfe\n"})


def test_the_merge_steps_do_not_ask_the_interface_parameters(tmp_path, caplog):
    """Слиянию нужны только имена интерфейсов (их `peers` берёт без службы хоста): параметры интерфейса без службы
    хоста не прочитать, и каждый такой вопрос оставил бы строку «параметры не прочитаны». Что строка одна и при
    многих отказах подряд — `test_peers_iface_names`."""
    caplog.set_level(logging.INFO, logger="awgbot.agent.peers")
    for sc in S.SCENARIOS:
        caplog.clear()
        C.merge(tmp_path / sc.name, sc, files=FILES)
        said = Counter(str(r.args[0]) for r in caplog.records
                       if r.name == "awgbot.agent.peers" and r.funcName == "iface" and isinstance(r.args, tuple))
        assert not said, (sc.name, said)


def test_the_peers_are_the_devices_of_the_result_without_the_records_the_slots_step_drops(tmp_path):
    """Конфиг строится по итоговой таблице устройств: запись копии на месте текущего слота, которую перенос
    не занял (её снимает шаг слотов), пиром не становится ни в одном сценарии другой линии."""
    dropped = 0
    for sc in S.SCENARIOS:
        if sc.line not in ("clean", "foreign"):
            continue
        got = C.merge(tmp_path / sc.name, sc, files=FILES)
        text = got.m.files["awg/awg0.conf"].decode()
        peers = core_conf.peers_of(core_conf.split(text)[1])
        want = C.rows(got.result, ("devices",), MAIN)
        assert [(p.pub, tuple(p.ips)) for p in peers] == [(k, (f"{a}/32",)) for k, a in want], sc.name
        here = {k for (k,) in C.rows(got.result, ("devices",), "SELECT public_key FROM devices")}
        taken = {new for _old, new in got.m.ids.pairs("device", "live")}
        for i in sorted(got.m.replaced - taken):
            for (pub,) in C.rows(got.copy, ("devices",), "SELECT public_key FROM devices WHERE id = ?", (i,)):
                if pub not in here:
                    assert pub not in text, sc.name
                    dropped += 1
    assert dropped, "в корпусе нет сценария, где шаг слотов снимает запись копии"
