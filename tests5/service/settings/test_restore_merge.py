"""Шаг слияния восстанавливаемой копии у файлов настроек: файл копии, поверх — живые значения по правилу
объявления (`Setting.restore`).

Цена ошибки: на новом сервере копия приносит адрес, порт SSH и фильтр входа чужого хоста (вход закрыт);
на том же — подсеть и порт, которые уже розданы в конфиги устройств, откатываются к копии.
"""
from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest
import yaml

from awgbot.agent import roles
from awgbot.agent.firewall.model import ENABLED, SSH_PORT
from awgbot.agent.kernel.conf import Files, place
from awgbot.agent.kernel.merging import MergeError
from awgbot.agent.peers.model import SUBNET_PREFIX
from awgbot.agent.settings import _merge, model
from awgbot.render.restore import restore_why
from tests5.fixtures.restore420 import scenarios as S
from tests5.service.backups import _corpus as C

DECLS = model.collect(tuple(d.model for d in roles.defs("server")))


def _doc(values: dict[model.Setting[object], object]) -> str:
    doc: dict[str, object] = {}
    for d, v in values.items():
        *head, last = place(d)[1].split(".")
        cur = doc
        for seg in head:
            cur = cast(dict[str, object], cur.setdefault(seg, {}))
        cur[last] = v
    return yaml.safe_dump(doc, allow_unicode=True)


def _read(tmp: Path, name: str, data: bytes) -> Files:
    (tmp / name).parent.mkdir(parents=True, exist_ok=True)
    (tmp / name).write_bytes(data)
    files = Files(tmp, read_only=True)
    files.declare(DECLS)
    return files


def test_the_declared_rules_per_line(tmp_path):
    name = place(ENABLED)[0]
    assert place(SSH_PORT)[0] == place(SUBNET_PREFIX)[0] == name
    copy = _doc({ENABLED: True, SSH_PORT: 2200, SUBNET_PREFIX: "10.9.1"}).encode()
    live = {ENABLED.key: False, SUBNET_PREFIX.key: "10.8.1"}
    decls = [ENABLED, SSH_PORT, SUBNET_PREFIX]
    for same, prefix in ((True, "10.8.1"), (False, "10.9.1")):
        got = _read(tmp_path / ("same" if same else "other"), name, _merge.merged(copy, decls, live, same=same))
        values = got.files()[name]
        assert values.get(ENABLED.key) is False
        assert SSH_PORT.key not in values                  # живого ключа нет — нет и в итоге
        assert values.get(SUBNET_PREFIX.key) == prefix


def test_a_copy_file_that_does_not_parse_fails_the_merge():
    with pytest.raises(MergeError):
        _merge.merged(b"a: [b\n", [ENABLED], {}, same=False)


def test_the_merged_file_is_read_by_the_settings_without_refusal(tmp_path):
    name = place(ENABLED)[0]
    copy = _doc({ENABLED: True, SSH_PORT: 2200, SUBNET_PREFIX: "10.9.1"}).encode()

    def live(etc):
        (etc / name).write_text(_doc({SSH_PORT: 2222, ENABLED: False}), encoding="utf-8")
    got = C.merge(tmp_path, S.by_name("clean_same"), files={name: copy}, etc=live)
    files = _read(tmp_path / "out", name, got.m.files[name])
    values = files.files()[name]
    assert not files.broken()
    assert (values[SSH_PORT.key], values[ENABLED.key], values[SUBNET_PREFIX.key]) == (2222, False, "10.9.1")


def test_a_live_file_that_does_not_parse_fails_the_merge_and_is_named(tmp_path):
    """Без него из итога пропали бы интерфейс, порт и фильтр этого хоста; файла нет в копии — живой остаётся как есть."""
    name = place(ENABLED)[0]
    copy = _doc({ENABLED: True}).encode()

    def live(etc):
        (etc / name).write_text("network: [\n", encoding="utf-8")
    with pytest.raises(MergeError, match=name) as e:
        C.merge(tmp_path / "a", S.by_name("clean_same"), files={name: copy}, etc=live)
    assert name in restore_why("merge", e.value.detail), "человеку не сказано, какой файл чинить"
    assert name not in C.merge(tmp_path / "b", S.by_name("clean_same"), files={}, etc=live).m.files


def test_a_file_missing_from_the_copy_is_not_laid_out(tmp_path):
    got = C.merge(tmp_path, S.by_name("same_same"))
    assert not [n for n in got.m.files if n.endswith(".yaml")]


def test_every_restore_rule_of_4_2_0_is_declared():
    rules = {d.key: d.restore for d in DECLS}
    current = {"app.network.server_host", "app.network.self_host", "app.network.ssh_port", "app.firewall.enabled",
               "app.firewall.ssh_allow", "app.firewall.open_tcp", "app.firewall.open_udp", "app.awg.interface"}
    line = {"app.network.subnet_prefix", "app.network.subnet_cidr", "app.network.server_port",
            "app.network.ip_host_start", "app.network.ip_host_end", "app.routing.lan_space",
            "app.routing.link_channel_port", "app.routing.gw_interface", "app.client_config.dns1",
            "app.client_config.dns2", "app.client_config.admin_dns", "app.awg.protocol_id", "app.awg.migration_dns"}
    assert {k for k, r in rules.items() if r == "current"} == current
    assert {k for k, r in rules.items() if r == "line"} == line
