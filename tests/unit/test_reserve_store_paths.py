"""Операторы журнала данных пары, слой базы журнала, хранилище пары и провайдеры записи DNS —
модулями агента (`agent/reserve/journal/store/`, `agent/reserve/pair/store.py`,
`agent/reserve/record/dnsapi/`); прежние пути (`util/rsvjrn`, `infra/db/{jrn,jrntail,reserve}`,
`util/dnsapi`) отдают те же объекты модулей.

Цена ошибки: прежний путь — копия модуля, а не он сам, — подмена атрибута по прежнему пути в
тестах и на стенде (`json_ok`, `SEG_MAX`, `opener.build`, `net4.urlopen`, чтение записи у
авторитетного сервера) не доходит до тела: тесты зелёные, а сеть настоящая и проба JSON — своя;
часть прежнего пакета, не записанная под прежним именем, собирается из файла агента вторым
модулем со своими глобалами; имя соседа прежнего слоя, оставшееся заглушкой, — «нет атрибута у
None» в первом вызове; примесь хвоста, выпавшая из `Database` или вставшая в другом порядке, —
другой метод под тем же именем.
"""
from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
STORE = "awgbot.agent.reserve.journal.store"
DNS = "awgbot.agent.reserve.record.dnsapi"

JRN_PARTS = ("admit", "apply", "classes", "counts", "event", "foreign", "moments", "moved", "opener", "rebase",
             "segments", "triggers")
DNS_PARTS = ("cloudflare", "common", "digitalplat", "duckdns", "dyndns2", "manual")

MOVED = ([("awgbot.util.rsvjrn", STORE)] + [(f"awgbot.util.rsvjrn.{p}", f"{STORE}.{p}") for p in JRN_PARTS]
         + [("awgbot.infra.db.jrn", f"{STORE}.jrn"), ("awgbot.infra.db.jrntail", f"{STORE}.jrntail"),
            ("awgbot.infra.db.reserve", "awgbot.agent.reserve.pair.store"), ("awgbot.util.dnsapi", DNS)]
         + [(f"awgbot.util.dnsapi.{p}", f"{DNS}.{p}") for p in DNS_PARTS])
IDS = [old for old, _new in MOVED]


def _path(module: str) -> Path:
    base = ROOT / module.replace(".", "/")
    return base / "__init__.py" if base.is_dir() else base.with_suffix(".py")


def test_every_file_of_the_moved_packages_has_its_previous_name():
    """Перечень сверяется с каталогами пакетов агента: часть, дописанная туда без строки здесь,
    не останется без проверки прежнего имени."""
    names = {new for _old, new in MOVED}
    for pkg in (STORE, DNS):
        files = sorted(p.stem for p in _path(pkg).parent.glob("*.py") if p.stem != "__init__")
        assert [f for f in files if f"{pkg}.{f}" not in names] == [], pkg


@pytest.mark.parametrize("old,new", MOVED, ids=IDS)
def test_the_previous_path_is_the_same_module_object(old, new):
    assert importlib.import_module(old) is importlib.import_module(new)


PARTS = [(old, new) for old, new in MOVED if old.rpartition(".")[0] in ("awgbot.util.rsvjrn", "awgbot.util.dnsapi")]


@pytest.mark.parametrize("old,new", PARTS, ids=[old for old, _new in PARTS])
def test_the_part_is_an_attribute_of_the_previous_package_too(old, new):
    """`from awgbot.util.rsvjrn import apply` и `import awgbot.util.rsvjrn.apply` — один модуль."""
    pkg, _, part = old.rpartition(".")
    assert getattr(importlib.import_module(pkg), part) is importlib.import_module(new)


@pytest.mark.parametrize("old,new", MOVED, ids=IDS)
def test_no_neighbour_name_is_left_a_stub(old, new):
    module = importlib.import_module(old)
    tree = ast.parse(_path(new).read_text(encoding="utf-8"))
    stubs = [n.target.id for n in tree.body
             if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name) and isinstance(n.annotation, ast.Name)
             and n.annotation.id == "Any" and isinstance(n.value, ast.Constant) and n.value.value is None]
    assert [name for name in stubs if getattr(module, name) is None] == [], f"{new}: имена соседей остались заглушками"


def test_the_neighbours_are_the_previous_layer_objects():
    """Имя, импортированное прежде на уровне модуля, — тот же объект; модуль — тот же модуль."""
    from awgbot.util import dbnames, fsatomic, jsonfile, net4, nets, timeutil
    from awgbot.util.dnsapi import common
    from awgbot.util.rsvjrn import admit, apply, classes, counts, opener, rebase, segments, triggers
    from awgbot.infra.db import jrn, reserve
    assert admit.rows_ok is dbnames.rows_ok and triggers.rows_sql is dbnames.rows_sql
    assert apply.OWN_ID is dbnames.OWN_ID and apply.rows_sql is dbnames.rows_sql
    assert classes.HOST_TRIMMED is dbnames.HOST_TRIMMED
    assert (rebase.OWN_ID, rebase.REFS, rebase.UNIQUE) == (dbnames.OWN_ID, dbnames.REFS, dbnames.UNIQUE)
    assert rebase.REMAPPED is dbnames.OWN_ID
    assert (rebase.ref_holds, rebase.refs_from, rebase.rows_sql) == (dbnames.ref_holds, dbnames.refs_from,
                                                                     dbnames.rows_sql)
    assert counts.timeutil is timeutil and opener.timeutil is timeutil and opener.jsonfile is jsonfile
    assert segments.fsatomic is fsatomic
    assert jrn._now_iso is timeutil.now_iso and jrn.timeutil is timeutil and reserve._now_iso is timeutil.now_iso
    assert common.net4 is net4 and common.nets is nets


def test_a_patch_on_the_previous_package_is_seen_by_the_body(monkeypatch):
    from awgbot.agent.reserve.journal import store
    from awgbot.util import rsvjrn
    probe = Exception("zz-probe: x")
    assert not store.is_refusal(probe)
    monkeypatch.setattr(rsvjrn, "REFUSAL_PREFIX", "zz-probe:")
    assert store.is_refusal(probe)


def test_a_patch_on_the_previous_dns_module_is_seen_by_the_body(monkeypatch):
    from awgbot.agent.reserve.record.dnsapi import common as body
    from awgbot.util.dnsapi import common
    monkeypatch.setattr(common, "_system_resolvers", lambda: [])
    with pytest.raises(body.DnsError):
        body.read_authoritative_ttl("probe.example.org")          # без резолвера — отказ до сети


def test_a_patch_of_the_ipv4_network_is_seen_by_the_providers(monkeypatch):
    from awgbot.agent.reserve.record.dnsapi import common as body
    from awgbot.util import net4
    seen = []

    class _Resp:
        status = 204

        def read(self):
            return b""

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def urlopen(req, timeout):
        seen.append((req.full_url, timeout))
        return _Resp()

    monkeypatch.setattr(net4, "urlopen", urlopen)
    assert body.http("GET", "https://probe.example.org/x") == (204, "")
    assert seen == [("https://probe.example.org/x", body.TIMEOUT)]


def test_the_test_network_guard_reaches_the_new_package():
    """Сеть тестов (`tests/netguard.py: quiet_dns`) подменяет чтение записи у прежнего пакета —
    это и есть пакет агента: тело и все, кто берёт имя у пакета, видят подставное чтение."""
    from awgbot.agent.reserve.record import dnsapi as body
    from awgbot.agent.reserve.record.dnsapi import common
    from awgbot.util import dnsapi
    assert body.read_authoritative is dnsapi.read_authoritative
    assert body.read_authoritative is not common.read_authoritative, "подставное чтение сети тестов не встало"
    with pytest.raises(body.DnsError):
        body.read_authoritative_ttl("probe.example.org")
    assert body.read_system("probe.example.org") == []


def test_a_patch_on_the_previous_db_module_is_seen_by_the_mixin(db, monkeypatch):
    monkeypatch.setattr("awgbot.infra.db.reserve._now_iso", lambda: "2001-01-01T00:00:00+03:00")
    db.reserve_traffic_archive("2001-01", "out", 1, 2)
    assert db.reserve_traffic_months()[0]["archived_at"] == "2001-01-01T00:00:00+03:00"
    monkeypatch.setattr("awgbot.infra.db.jrn._now_iso", lambda: "2002-02-02T00:00:00+03:00")
    assert db.jrn_fence(why="probe") is not None
    assert db.jrn_meta()["changed_at"] == "2002-02-02T00:00:00+03:00"


def test_the_database_keeps_the_journal_mixins_in_their_order():
    """Прежде хвост был предком примеси журнала: порядок разрешения имён у `Database` — тот же,
    обе примеси — с нового пути."""
    from awgbot.agent.reserve.journal.store.jrn import JrnMixin
    from awgbot.agent.reserve.journal.store.jrntail import JrnTailMixin
    from awgbot.agent.reserve.pair.store import ReserveMixin
    from awgbot.infra.db import Database
    from awgbot.infra.db.listsnap import ListSnapMixin
    mro = Database.__mro__
    at = mro.index(ReserveMixin)
    assert mro[at:at + 4] == (ReserveMixin, JrnMixin, JrnTailMixin, ListSnapMixin)
    assert JrnMixin.__bases__ == (object,) and JrnTailMixin.__bases__ == (object,)


@pytest.mark.parametrize("new", sorted({n for _o, n in MOVED}))
def test_the_agent_part_imports_nothing_of_the_previous_layer(new):
    tree = ast.parse(_path(new).read_text(encoding="utf-8"))
    bad = []
    for node in ast.walk(tree):
        mods = [node.module or ""] if isinstance(node, ast.ImportFrom) and not node.level else \
            [a.name for a in node.names] if isinstance(node, ast.Import) else []
        bad += [m for m in mods if m.startswith(("awgbot.domain", "awgbot.infra", "awgbot.util", "awgbot.runtime",
                                                 "awgbot.bot", "awgbot.tools"))]
    assert bad == [], f"{new}: {bad}"
