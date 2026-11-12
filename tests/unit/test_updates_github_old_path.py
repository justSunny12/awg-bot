"""Выпуски на GitHub в модуле агента (`awgbot/agent/updates/github/`) и прежний
путь `awgbot.infra.updates`: части прежнего пути — те же объекты модулей, а не
копии; подмены, которые тесты и вызывающие ставят на прежнем пути (имя пакета,
атрибут модуля, опенер сети, настройки установки), доходят до тела; подмена
мимо тела — не тихий зелёный тест, а запрос, который сторож сети закрывает.

Цена ошибки: подмена `updates._request`, переставшая доходить до тела, даёт
зелёный тест и настоящий запрос к GitHub — с машины без сети тест ждёт
таймаута, с сетью — тратит лимит API и зависит от чужого ответа.
"""
from __future__ import annotations

import hashlib
import importlib
import json
import os
import subprocess
import sys
import urllib.error
from email.message import Message
from pathlib import Path

import pytest

from awgbot.common import config as cfg
from awgbot.infra import updates
from awgbot.agent.updates.github import fetch, meta, pick, release
from tests import netguard

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
PARTS = {"model": release, "meta": meta, "pick": pick, "github": fetch}


# ── прежний путь — те же объекты ────────────────────────────────────────────

@pytest.mark.parametrize("old", sorted(PARTS))
def test_the_old_path_of_each_part_is_the_module_of_the_agent(old):
    assert importlib.import_module(f"awgbot.infra.updates.{old}") is PARTS[old]
    assert getattr(updates, old) is PARTS[old]


@pytest.mark.parametrize("name, part", [
    ("UpdateError", release), ("Release", release), ("parse_version", release), ("version_at_least", release),
    ("_SEMVER_RE", release), ("_REQUIRES_RE", release), ("_AUDIENCE_RE", release), ("_ROLE_KEY", release),
    ("_ROLE_TAG", release), ("_GENERATION_RE", release),
    ("MetaError", meta), ("META_ONLY_FROM", meta),
    ("_API", fetch), ("_TIMEOUT", fetch), ("_request", fetch), ("_digest_hex", fetch), ("list_releases", fetch),
    ("_strip_tag", fetch), ("download_asset", fetch), ("release_body", fetch),
    ("next_release", pick), ("_is_release_build", pick), ("pick_target", pick), ("waiting_target", pick),
    ("chain_need", pick), ("skipped", pick),
])
def test_the_package_gives_the_very_objects_of_the_body(name, part):
    assert getattr(updates, name) is getattr(part, name)


def test_the_neighbours_of_the_old_layer_are_the_modules_themselves():
    """Сосед — сам модуль: подмена его атрибута в тесте видна телу в момент вызова."""
    from awgbot.util import net4
    assert fetch.config is cfg and pick.config is cfg
    assert fetch.net4 is net4
    assert fetch._up() is updates and pick._up is fetch._up


def test_the_bytes_classes_stay_on_the_old_path_under_their_old_module_name():
    assert fetch.Asset.__module__ == fetch.Body.__module__ == "awgbot.infra.updates.github"
    assert issubclass(fetch.Asset, bytes) and issubclass(fetch.Body, bytes)
    assert fetch.Asset(b"x").sig == b"" and dict(fetch.Body(b"x").headers) == {}


# ── подмены на прежнем пути доходят до тела ─────────────────────────────────

def _release(tag: str, *, meta_digest: str = "", with_asset: bool = True) -> dict:
    assets = []
    if with_asset:
        assets.append({"name": cfg.UPDATES_ASSET_NAME, "browser_download_url": f"https://example.org/{tag}/tgz",
                       "digest": "sha256:" + hashlib.sha256(tag.encode()).hexdigest()})
    if meta_digest:
        assets.append({"name": cfg.UPDATES_META_ASSET_NAME, "browser_download_url": f"https://example.org/{tag}/meta",
                       "digest": "sha256:" + meta_digest, "size": 100})
    return {"tag_name": tag, "name": tag, "body": f"notes {tag}", "draft": False, "prerelease": False,
            "assets": assets}


@pytest.fixture()
def net(monkeypatch):
    """Подставной GitHub на имени пакета прежнего пути; запросы записываются."""
    state: dict = {"answers": {}, "calls": []}

    def request(url: str, accept: str) -> bytes:
        state["calls"].append(url)
        return state["answers"][url]
    monkeypatch.setattr(updates, "_request", request)
    monkeypatch.setattr(cfg, "INSTALLED_VERSION", "4.1.0")
    return state


def _listing() -> str:
    return f"{fetch._API}/repos/{cfg.UPDATES_REPO}/releases?per_page=100"


def test_a_request_substitute_on_the_package_serves_list_meta_and_download_of_the_body(net):
    blob = json.dumps({"schema": meta.SCHEMA, "version": "4.2.0", "awg_gen": 1,
                       "roles": {"main": {"requires": "4.1.0"}}}).encode()
    net["answers"][_listing()] = json.dumps([
        _release("v4.1.0"), _release("v4.2.0", meta_digest=hashlib.sha256(blob).hexdigest())]).encode()
    net["answers"]["https://example.org/v4.2.0/meta"] = blob
    net["answers"]["https://example.org/v4.2.0/tgz"] = b"v4.2.0"
    got = fetch.list_releases()
    assert [r.tag for r in got] == ["v4.1.0", "v4.2.0"]
    assert got[1].meta is not None and got[1].meta["version"] == "4.2.0", "метаданные — через ту же подмену"
    assert bytes(fetch.download_asset(got[1])) == b"v4.2.0"
    assert net["calls"] == [_listing(), "https://example.org/v4.2.0/meta", "https://example.org/v4.2.0/tgz"]


def test_the_repo_and_the_installed_version_are_read_at_call_time(net, monkeypatch):
    monkeypatch.setattr(cfg, "UPDATES_REPO", "owner/elsewhere")
    net["answers"][_listing()] = json.dumps([_release("v4.1.0"), _release("v4.2.0")]).encode()
    assert "owner/elsewhere" in _listing()

    def decide(installed, releases, role, generation):
        return installed, role
    assert pick.next_release(decide=decide) == ((4, 1, 0), cfg.ROLE or "")
    assert net["calls"] == [_listing()], "адрес списка — по настройке в момент вызова"
    monkeypatch.setattr(cfg, "INSTALLED_VERSION", "4.2.0")
    monkeypatch.setattr(cfg, "ROLE", "gateway")
    assert pick.next_release(decide=decide) == ((4, 2, 0), "gateway")
    monkeypatch.setattr(cfg, "INSTALLED_VERSION", "4.0.7")
    assert pick.next_release(decide=decide) is None, "установленной версии нет среди выпусков — обновлений нет"


def test_a_list_substitute_on_the_package_reaches_the_choice_and_the_notes(monkeypatch):
    monkeypatch.setattr(cfg, "INSTALLED_VERSION", "4.1.0")

    def rel(tag: str) -> release.Release:
        return release.Release(tag=tag, version=release.parse_version(tag), body=f"notes {tag}", asset_url=None,
                               sha256=None, meta={"schema": 1, "version": tag[1:], "awg_gen": 1,
                                                  "roles": {"main": {"requires": "4.1.0"}}})
    seen = []
    monkeypatch.setattr(updates, "list_releases", lambda **kw: (seen.append(kw), [rel("v4.1.0"), rel("v4.2.0")])[1])
    assert pick.next_release(role="main").tag == "v4.2.0"
    assert fetch.release_body("v4.2.0") == "notes v4.2.0"
    assert seen == [{}, {"fetch_meta": False}], "подмена списка на пакете дошла до выбора цели и до тела выпуска"


def test_an_opener_substitute_on_the_old_module_reaches_the_request_with_ten_seconds(monkeypatch):
    class Resp:
        headers = {"Link": ""}

        def read(self) -> bytes:
            return b"[]"

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    timeouts = []
    gh = importlib.import_module("awgbot.infra.updates.github")
    monkeypatch.setattr(gh.net4, "urlopen", lambda req, timeout=None, data=None: (timeouts.append(timeout), Resp())[1])
    assert fetch._request(_listing(), "application/json") == b"[]"
    assert timeouts == [10]


def test_the_display_clock_is_taken_at_call_time(monkeypatch):
    from awgbot.util import timeutil
    monkeypatch.setattr(timeutil, "fmt_clock_ui", lambda when: "CLOCK")
    hdrs = Message()
    hdrs["x-ratelimit-remaining"], hdrs["x-ratelimit-reset"] = "0", "1700000000"
    err = urllib.error.HTTPError("https://api.github.com/x", 403, "Forbidden", hdrs, None)
    assert fetch._http_error(err, "api.github.com").endswith("CLOCK")


def test_importing_the_package_does_not_pull_in_the_display_clock():
    """Часы показа тело импортировало внутри функции — так и осталось."""
    code = "import sys, awgbot.infra.updates; print('awgbot.util.timeutil' in sys.modules)"
    env = {**os.environ, "PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1"}
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    assert r.stdout.strip() == "False"


def test_the_release_tool_reads_the_schema_from_the_body_file():
    from tools import release_meta
    schema = release_meta._schema()
    assert Path(schema.__file__).resolve() == Path(meta.__file__).resolve()
    assert schema.SCHEMA == meta.SCHEMA and schema.META_ONLY_FROM == meta.META_ONLY_FROM


# ── подмена мимо тела: сеть закрыта, а не тихий зелёный тест ────────────────

def test_a_substitute_that_misses_the_body_meets_the_closed_network(monkeypatch):
    """Подмена `_request` на модуле тела, а не на пакете: список выпусков зовёт
    сеть через пакет, подмена не срабатывает — настоящий запрос упирается в
    сторож сети сразу (без ожидания таймаута), и попытка записана."""
    missed = []
    monkeypatch.setattr(fetch, "_request", lambda url, accept: missed.append(url) or b"[]")
    monkeypatch.setattr(fetch, "_RETRY_PAUSE", 0)
    netguard.take()
    with pytest.raises(updates.UpdateError):
        fetch.list_releases(fetch_meta=False)
    tried = netguard.take()
    assert missed == [], "подмена на модуле тела мимо пакета не срабатывает"
    assert tried and all("api.github.com" in t for t in tried), tried
    assert len(tried) == fetch._ATTEMPTS, "каждая попытка закрыта сторожем, ни одна не ушла"
