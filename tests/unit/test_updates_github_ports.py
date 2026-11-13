"""Выпуски на GitHub в модуле агента (`awgbot/agent/updates/github/`): клиент `GitHub`
получает соседей портами конструктора — сеть «только IPv4» и часы показа — и ничего
не ждёт вписанным снаружи; настройки установки читает в момент вызова; сеть и список
выпусков зовёт через себя — подмена метода на экземпляре доходит до всех его частей;
клиент процесса (`awgbot/domain/releases.py`) собран над прежним слоем и читает
соседа в момент вызова; подмена мимо экземпляра — не тихий зелёный тест, а запрос,
который сторож сети закрывает.

Цена ошибки: имя, вписанное в модуль снаружи, — клиент «переехал», а без прежнего
слоя падает на первой проверке обновлений; подмена `_request`, переставшая доходить
до тела, даёт зелёный тест и настоящий запрос к GitHub — с машины без сети тест ждёт
таймаута, с сетью — тратит лимит API и зависит от чужого ответа; потерянный таймаут
запроса — проверка обновлений держит такт дольше правила.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import urllib.error
from datetime import datetime
from email.message import Message
from pathlib import Path

import pytest

from awgbot.agent.updates.github import fetch, meta, pick, release
from awgbot.common import config as cfg
from awgbot.common.netbytes import Asset, Body
from awgbot.domain.releases import github as ghub
from tests import netguard

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
PARTS = ("release", "meta", "pick", "fetch")


def _run(code: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)


# ── соседи — портами ─────────────────────────────────────────────────────────

def test_the_parts_are_imported_without_the_previous_layer():
    """Пакет собирается сам: импорт не тянет ни одного модуля прежнего слоя и не
    оставляет имён, которые кто-то обязан вписать."""
    code = ("import importlib, sys\n"
            f"mods = [importlib.import_module('awgbot.agent.updates.github.' + p) for p in {PARTS!r}]\n"
            "empty = [f'{x.__name__}.{k}' for x in mods for k, v in vars(x).items()\n"
            "         if v is None and not k.startswith('__')]\n"
            "assert not empty, empty\n"
            "old = sorted(n for n in sys.modules if n.startswith(('awgbot.domain', 'awgbot.infra', 'awgbot.util',\n"
            "                                                     'awgbot.runtime')))\n"
            "assert not old, old\n")
    got = _run(code)
    assert got.returncode == 0, got.stderr[-2000:]


class _Resp:
    def __init__(self, body: bytes, headers: dict | None = None) -> None:
        self._body = body
        if headers is not None:
            self.headers = headers

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _Net:
    """Сеть портом: ответы по очереди (исключение — бросается), вызовы записаны."""

    def __init__(self, *answers) -> None:
        self.answers = list(answers)
        self.calls: list[tuple[str, float | None, dict]] = []

    def urlopen(self, req, timeout):
        self.calls.append((req.full_url, timeout, dict(req.header_items())))
        got = self.answers.pop(0)
        if isinstance(got, BaseException):
            raise got
        return got


class _Clock:
    def __init__(self) -> None:
        self.asked: list[datetime] = []

    def fmt_clock_ui(self, at):
        self.asked.append(at)
        return "CLOCK"


def test_the_request_goes_through_the_net_port_with_ten_seconds():
    net = _Net(_Resp(b"[]", {"Link": "x"}))
    got = fetch.GitHub(net=net, clock=_Clock())._request("https://api.github.com/x", "application/json")
    assert got == b"[]" and isinstance(got, Body) and got.headers == {"Link": "x"}
    [(url, timeout, headers)] = net.calls
    assert url == "https://api.github.com/x" and timeout == 10 == fetch._TIMEOUT
    assert headers["Accept"] == "application/json" and headers["User-agent"] == "awg-bot-updater"


def test_a_network_failure_of_the_port_is_retried_and_an_http_answer_is_not(monkeypatch):
    monkeypatch.setattr(fetch, "_RETRY_PAUSE", 0)
    net = _Net(OSError("DUMMY"), TimeoutError("DUMMY"), _Resp(b"ok"))
    assert fetch.GitHub(net=net, clock=_Clock())._request("https://api.github.com/x", "a/b") == b"ok"
    assert len(net.calls) == 3 == fetch._ATTEMPTS and {t for _u, t, _h in net.calls} == {10}
    net = _Net(OSError("DUMMY"), OSError("DUMMY"), OSError("DUMMY-last"), _Resp(b"late"))
    with pytest.raises(release.UpdateError, match="DUMMY-last"):
        fetch.GitHub(net=net, clock=_Clock())._request("https://api.github.com/x", "a/b")
    assert len(net.calls) == 3, "после трёх попыток клиент не стучит"
    net = _Net(urllib.error.HTTPError("https://api.github.com/x", 500, "Server Error", Message(), None), _Resp(b"no"))
    with pytest.raises(release.UpdateError, match="GitHub HTTP 500"):
        fetch.GitHub(net=net, clock=_Clock())._request("https://api.github.com/x", "a/b")
    assert len(net.calls) == 1


def test_the_reset_time_of_the_api_limit_is_asked_from_the_clock_port():
    hdrs = Message()
    hdrs["x-ratelimit-remaining"], hdrs["x-ratelimit-reset"] = "0", "1700000000"
    err = urllib.error.HTTPError("https://api.github.com/x", 403, "Forbidden", hdrs, None)
    clock = _Clock()
    hub = fetch.GitHub(net=_Net(err), clock=clock)
    with pytest.raises(release.UpdateError) as e:
        hub._request("https://api.github.com/x", "a/b")
    assert str(e.value).endswith("CLOCK") and [at.timestamp() for at in clock.asked] == [1700000000.0]
    plain = urllib.error.HTTPError("https://api.github.com/x", 404, "Not Found", Message(), None)
    assert not hub._http_error(plain, "api.github.com").endswith("CLOCK") and len(clock.asked) == 1


def test_the_bytes_classes_are_plain_bytes_with_an_attachment():
    assert issubclass(Asset, bytes) and issubclass(Body, bytes)
    assert Asset(b"x").sig == b"" and dict(Body(b"x").headers) == {}
    assert hashlib.sha256(Asset(b"x")).hexdigest() == hashlib.sha256(b"x").hexdigest()


# ── экземпляр — узел подмен ──────────────────────────────────────────────────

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
def hub():
    """Свой клиент с сетью, в которую ходить нельзя: всё — подменой на экземпляре."""
    return fetch.GitHub(net=_Net(), clock=_Clock())


@pytest.fixture()
def net(hub, monkeypatch):
    """Подставной GitHub на методе экземпляра; запросы записываются."""
    state: dict = {"answers": {}, "calls": []}

    def request(url: str, accept: str) -> bytes:
        state["calls"].append(url)
        return state["answers"][url]
    monkeypatch.setattr(hub, "_request", request)
    monkeypatch.setattr(cfg, "INSTALLED_VERSION", "4.1.0")
    return state


def _listing() -> str:
    return f"{fetch._API}/repos/{cfg.UPDATES_REPO}/releases?per_page=100"


def test_a_request_substitute_on_the_instance_serves_list_meta_and_download(hub, net):
    blob = json.dumps({"schema": meta.SCHEMA, "version": "4.2.0", "awg_gen": 1,
                       "roles": {"main": {"requires": "4.1.0"}}}).encode()
    net["answers"][_listing()] = json.dumps([
        _release("v4.1.0"), _release("v4.2.0", meta_digest=hashlib.sha256(blob).hexdigest())]).encode()
    net["answers"]["https://example.org/v4.2.0/meta"] = blob
    net["answers"]["https://example.org/v4.2.0/tgz"] = b"v4.2.0"
    got = hub.list_releases()
    assert [r.tag for r in got] == ["v4.1.0", "v4.2.0"]
    assert got[1].meta is not None and got[1].meta["version"] == "4.2.0", "метаданные — через ту же подмену"
    assert bytes(hub.download_asset(got[1])) == b"v4.2.0"
    assert net["calls"] == [_listing(), "https://example.org/v4.2.0/meta", "https://example.org/v4.2.0/tgz"]


def test_the_repo_and_the_installed_version_are_read_at_call_time(hub, net, monkeypatch):
    monkeypatch.setattr(cfg, "UPDATES_REPO", "owner/elsewhere")
    net["answers"][_listing()] = json.dumps([_release("v4.1.0"), _release("v4.2.0")]).encode()
    assert "owner/elsewhere" in _listing()

    def decide(installed, releases, role, generation):
        return installed, role
    assert hub.next_release(decide=decide) == ((4, 1, 0), cfg.ROLE or "")
    assert net["calls"] == [_listing()], "адрес списка — по настройке в момент вызова"
    monkeypatch.setattr(cfg, "INSTALLED_VERSION", "4.2.0")
    monkeypatch.setattr(cfg, "ROLE", "gateway")
    assert hub.next_release(decide=decide) == ((4, 2, 0), "gateway")
    monkeypatch.setattr(cfg, "INSTALLED_VERSION", "4.0.7")
    assert hub.next_release(decide=decide) is None, "установленной версии нет среди выпусков — обновлений нет"


def test_a_list_substitute_on_the_instance_reaches_the_choice_and_the_notes(hub, monkeypatch):
    monkeypatch.setattr(cfg, "INSTALLED_VERSION", "4.1.0")

    def rel(tag: str) -> release.Release:
        return release.Release(tag=tag, version=release.parse_version(tag), body=f"notes {tag}", asset_url=None,
                               sha256=None, meta={"schema": 1, "version": tag[1:], "awg_gen": 1,
                                                  "roles": {"main": {"requires": "4.1.0"}}})
    seen = []
    monkeypatch.setattr(hub, "list_releases", lambda **kw: (seen.append(kw), [rel("v4.1.0"), rel("v4.2.0")])[1])
    assert hub.next_release(role="main").tag == "v4.2.0"
    assert hub.release_body("v4.2.0") == "notes v4.2.0"
    assert seen == [{}, {"fetch_meta": False}], "подмена списка на экземпляре дошла до выбора цели и до тела выпуска"


def test_the_choice_of_the_instance_is_the_pure_choice_of_the_list(hub, monkeypatch):
    """`next_release` — список через экземпляр и чистый выбор `pick` над ним."""
    monkeypatch.setattr(cfg, "INSTALLED_VERSION", "4.1.0")
    rels = [release.Release(tag=t, version=release.parse_version(t), body="", asset_url=None, sha256=None,
                            meta={"schema": 1, "version": t[1:], "awg_gen": 1, "roles": {"main": {"requires": "4.1.0"}}})
            for t in ("v4.1.0", "v4.2.0", "v4.3.0")]
    monkeypatch.setattr(hub, "list_releases", lambda **kw: rels)
    assert hub.next_release(role="main") is pick.pick_target((4, 1, 0), rels, "main")
    assert hub.next_release(role="main", peer=lambda need: False) is pick.pick_target((4, 1, 0), rels, "main", None,
                                                                                    lambda need: False)


# ── клиент процесса над прежним слоем ────────────────────────────────────────

def test_the_client_of_the_process_is_the_class_of_the_agent():
    assert type(ghub) is fetch.GitHub


def test_the_net_of_the_process_client_is_read_at_call_time_with_ten_seconds(monkeypatch):
    from awgbot.util import net4
    timeouts = []
    monkeypatch.setattr(net4, "urlopen",
                        lambda req, timeout=None, data=None: (timeouts.append(timeout), _Resp(b"[]", {"Link": ""}))[1])
    assert ghub._request(_listing(), "application/json") == b"[]"
    assert timeouts == [10]


def test_the_display_clock_of_the_process_client_is_taken_at_call_time(monkeypatch):
    from awgbot.util import timeutil
    monkeypatch.setattr(timeutil, "fmt_clock_ui", lambda when: "CLOCK")
    hdrs = Message()
    hdrs["x-ratelimit-remaining"], hdrs["x-ratelimit-reset"] = "0", "1700000000"
    err = urllib.error.HTTPError("https://api.github.com/x", 403, "Forbidden", hdrs, None)
    assert ghub._http_error(err, "api.github.com").endswith("CLOCK")


def test_assembling_the_process_client_does_not_pull_in_the_display_clock():
    """Часы показа прежний путь импортировал внутри функции — так и осталось."""
    r = _run("import sys, awgbot.domain.releases; print('awgbot.util.timeutil' in sys.modules)")
    assert r.returncode == 0, r.stderr[-2000:]
    assert r.stdout.strip() == "False"


def test_the_release_tool_reads_the_schema_from_the_body_file():
    from tools import release_meta
    schema = release_meta._schema()
    assert Path(schema.__file__).resolve() == Path(meta.__file__).resolve()
    assert schema.SCHEMA == meta.SCHEMA and schema.META_ONLY_FROM == meta.META_ONLY_FROM


# ── подмена мимо экземпляра: сеть закрыта, а не тихий зелёный тест ───────────

def test_a_substitute_that_misses_the_instance_meets_the_closed_network(hub, monkeypatch):
    """Подмена `_request` на другом экземпляре, а не на клиенте процесса: его список
    выпусков зовёт сеть через себя, подмена не срабатывает — настоящий запрос
    упирается в сторож сети сразу (без ожидания таймаута), и попытка записана."""
    missed = []
    monkeypatch.setattr(hub, "_request", lambda url, accept: missed.append(url) or b"[]")
    monkeypatch.setattr(fetch, "_RETRY_PAUSE", 0)
    netguard.take()
    with pytest.raises(release.UpdateError):
        ghub.list_releases(fetch_meta=False)
    tried = netguard.take()
    assert missed == [], "подмена на чужом экземпляре до клиента процесса не доходит"
    assert tried and all("api.github.com" in t for t in tried), tried
    assert len(tried) == fetch._ATTEMPTS, "каждая попытка закрыта сторожем, ни одна не ушла"
