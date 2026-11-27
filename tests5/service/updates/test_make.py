"""Самопроверка стенда updates (`_make.py`): GitHub за `net4.urlopen`, слоты шлюзов, метки установщика, приём архива
службой хоста, подмена своей версии.

Цена ошибки: подставной GitHub отдаёт выпуски не по форме API — тесты проверки падают по ошибке стенда или, хуже,
проходят на списке, которого GitHub не отдаст; «сеть лежит» стенда повторяется паузами и тест ждёт настоящее время;
подставные слоты шлют слово шлюзу другой линии — тест «не участник» зелёный на сломанном стенде; приём архива
читает не то, что модуль передал дескриптором.
"""
from __future__ import annotations

import json
import os
import urllib.error

import pytest

from awgbot.agent.slots.model import Channel, Link, Slot
from awgbot.agent.updates.github import meta as release_meta
from awgbot.common import net4
from awgbot.proto import release

from ._make import (ASSET, META, NEWER, ORIGINAL, OTHER_LINE, REPO, VERSION, Fleet, GitHub, Gw, Marks, accept_apply,
                    archive_of, bare, installed_as, ports, sha_of)


def test_github_lists_releases_newest_first_with_assets_by_api_form():
    gh = GitHub()
    gh.add(VERSION)
    gh.add(NEWER, body="DUMMY")
    with gh.urlopen(f"https://api.github.com/repos/{REPO}/releases?per_page=100") as r:
        got = json.loads(r.read())
    assert [x["tag_name"] for x in got] == ["v" + NEWER, "v" + VERSION]
    names = [a["name"] for a in got[0]["assets"]]
    assert names == [ASSET, ASSET + ".sig", META]
    arch = got[0]["assets"][0]
    assert arch["digest"] == "sha256:" + sha_of(archive_of("v" + NEWER))
    assert gh.urlopen(arch["url"]).read() == gh.urlopen(arch["browser_download_url"]).read() == archive_of("v" + NEWER)


def test_the_release_description_names_the_line_and_minimums():
    gh = GitHub()
    gh.add(NEWER, requires=VERSION, gw_requires=None)
    meta = next(a for a in gh.releases[0]["assets"] if a["name"] == META)
    doc = json.loads(gh.urlopen(meta["url"]).read())
    assert doc == {"schema": release_meta.SCHEMA, "version": NEWER, "awg_gen": 1, "compat_floor": release.LINE,
                   "roles": {"main": {"requires": VERSION}}}
    gh.add(OTHER_LINE, line=None)
    meta = next(a for a in gh.releases[1]["assets"] if a["name"] == META)
    assert "compat_floor" not in json.loads(gh.urlopen(meta["url"]).read())


def test_github_down_is_an_http_error_and_every_request_is_recorded_with_its_deadline():
    gh = GitHub()
    gh.down = True
    with pytest.raises(urllib.error.HTTPError):
        gh.urlopen(f"https://api.github.com/repos/{REPO}/releases", timeout=7)
    assert [(a.timeout, a.url.endswith("/releases")) for a in gh.asked] == [(7, True)]
    gh.down = False
    gh.urlopen(f"https://api.github.com/repos/{REPO}/releases")
    assert gh.asked[-1].timeout == net4.TIMEOUT_S, "запрос без явного срока — срок правила проекта"


def test_an_unknown_address_is_not_found():
    with pytest.raises(urllib.error.HTTPError) as e:
        GitHub().urlopen("https://example.org/elsewhere")
    assert e.value.code == 404


def test_the_fleet_speaks_only_to_online_gateways_of_its_line():
    f = Fleet().add(Gw(1), Gw(2, usable=False), Gw(3, online=False))
    assert f.slots.say(1, "upd", {"id": "0011aabb"}) is True
    assert f.slots.say(2, "upd", {"id": "0011aabb"}) is False
    assert f.slots.say(3, "upd", {"id": "0011aabb"}) is False
    assert f.order() == [1]
    assert isinstance(f.slots.get(1), Slot) and isinstance(f.slots.channel(2), Channel)
    assert f.slots.channel(2).other is not None and f.slots.channel(1).other is None
    assert isinstance(f.slots.link(1), Link) and f.slots.link(1).rekey.busy is False
    f.rekeying.add(1)
    assert f.slots.link(1).rekey.busy is True
    f.active = 2
    assert f.routing.active().slot == 2


def test_the_marks_are_files_in_the_data_directory(tmp_path):
    m = Marks(tmp_path / "data")
    m.installed("v" + VERSION)
    assert m.text("installed-digest").strip() == f"{VERSION} {sha_of(archive_of('v' + VERSION))}"
    mark = m.rolled(version=NEWER, prev=VERSION, minutes=3)
    assert m.json("update-rolled-back") == mark and mark["minutes"] == 3
    m.guard()
    assert m.text("update-guard").startswith("VERSION=")
    m.drop("update-guard")
    assert not m.has("update-guard")


def test_the_ports_start_as_a_release_build_with_a_free_installer(tmp_path):
    p = ports(tmp_path)
    assert p.marks.has("installed-digest")
    assert p.host.of("update", __import__("awgbot.core.update.api", fromlist=["Api"]).Api).state().busy is False
    assert p.hold.held() is None


def test_the_accepted_archive_is_read_from_the_descriptor(tmp_path):
    p = ports(tmp_path)
    got = accept_apply(p)
    f = tmp_path / "a.tgz"
    f.write_bytes(b"DUMMY-bytes")
    fd = os.open(f, os.O_RDONLY)
    try:
        from awgbot.core.update import api as update_api
        ans = p.host.of("update", update_api.Api).apply(fd, "DUMMY-sig", "", sha_of(b"DUMMY-bytes"))
    finally:
        os.close(fd)
    assert got[0].archive == b"DUMMY-bytes" and got[0].sig == "DUMMY-sig" and ans.sha256 == sha_of(b"DUMMY-bytes")


def test_the_new_version_replaces_the_own_one(monkeypatch):
    installed_as(monkeypatch, NEWER)
    assert release.VERSION == NEWER
    monkeypatch.undo()
    assert release.VERSION == ORIGINAL


def test_bare_drops_only_a_leading_v():
    assert (bare("v5.0.0"), bare("5.0.0"), bare("")) == ("5.0.0", "5.0.0", "")
