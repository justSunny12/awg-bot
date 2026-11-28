"""Реестр владения (`proto/owners.toml`) и его загрузчик (`proto/owners.py`).

Загрузчик принимает собранный реестр поставки и отвергает запись не по шапке реестра. Цена
ошибки: реестр — единственный источник перечней таблиц, ключей и прав классов клиентов для сбора
схемы, копий и службы хоста; запись, которую загрузчик пропустил
не по форме, ломает их молча, а отвергнутая зря — старт агента и службы хоста.
"""
from __future__ import annotations

import re
import tomllib

import pytest

from awgbot.proto import owners

SHIPPED = tomllib.loads(owners.PATH.read_text(encoding="utf-8"))
KINDS = ("db", "state", "stateprefix", "conf", "file", "sock", "unit", "nft", "iface", "netns", "user", "op",
         "tool", "retired")
# владелец и элементы reads/writes — шапка реестра («модуль с частью впереди»; часть целиком — `core`, `bot`;
# `external` — владелец юнита системы)
OWNER_FORM = re.compile(r"(agent|core)(\.[a-z][a-z0-9_]*)+|core|bot|installer|tool\.[a-z][a-z0-9_]*|upgrade42|external")


def test_the_shipped_registry_loads():
    assert owners.load() is not None


def test_the_shipped_registry_has_only_the_kinds_of_the_header():
    assert set(SHIPPED) <= set(KINDS), f"виды вне шапки: {sorted(set(SHIPPED) - set(KINDS))}"


def test_there_are_no_retired_or_moved_keys_in_five_zero_zero():
    """`[retired.state]` и `[_move]` — только для ключей, снятых или переехавших между выпусками 5.x; в 5.0.0
    таких нет (ключи 4.2.x знает только программа переноса)."""
    assert "retired" not in SHIPPED and "_move" not in SHIPPED
    assert not any(k.startswith("_") for k in SHIPPED), "в собранном реестре осталась служебная часть сборки"


def test_every_owner_and_reader_is_of_a_form_of_the_header():
    wrong = sorted({(kind, name, who) for kind, recs in SHIPPED.items() for name, r in recs.items()
                    if isinstance(r, dict)
                    for who in [r.get("owner", "")] + list(r.get("reads", [])) + list(r.get("writes", []))
                    if who and not OWNER_FORM.fullmatch(who)})
    assert wrong == [], "владелец или читатель не по форме шапки"
    foreign = sorted((kind, name) for kind, recs in SHIPPED.items() for name, r in recs.items()
                     if isinstance(r, dict) and r.get("owner") == "external" and kind != "unit")
    assert foreign == [], "владелец external не у юнита системы"


def test_the_kernel_keeps_only_its_line_mark_and_the_boot_mark_is_healths():
    """`host_boot_id` — факт «загрузка хоста» у `health`; у ядра остаётся только `db_line`."""
    assert SHIPPED["state"]["st_kernel"] == {"owner": "agent.kernel", "keys": ["db_line"], "data": []}
    assert "host_boot_id" in SHIPPED["state"]["st_health"]["keys"]


def test_the_kernel_owns_its_service_tables_and_the_secrets_file():
    for table in ("action_log", "kernel_idem", "ev_outbox"):
        assert SHIPPED["db"][table]["owner"] == "agent.kernel", f"{table} не за ядром"
    assert SHIPPED["conf"]["agent/secrets.env"]["owner"] == "agent.kernel"
    files = SHIPPED.get("file", {})
    assert not any("ui-4.2" in name for name in files), "следы интерфейса 4.2.x в реестре 5.0.0"


# ── загрузчик: запись по шапке ───────────────────────────────────────────────

GOOD = '''
[db.widgets]
owner = "agent.health"
reads = ["agent.peers", "bot"]
backup = "out"

[db.gadgets]
owner = "agent.health"
backup = "out"

[state.st_health]
owner = "agent.health"
keys = ["probe_at", "probe_N", "probe_seen_*"]
data = ["probe_at"]
secret = ["probe_at"]

[stateprefix."probe_seen_"]
backup = "out"

[conf."agent/health.yaml"]
owner = "agent.settings"

[file."/var/lib/awg-bot/probe"]
owner = "agent.health"
writes = ["installer"]

[op."host.boot"]
owner = "core.host"
clients = ["agent", "cli"]

[tool.probe]
part = "agent"
reads = ["agent.health"]

[unit."awg-probe.service"]
owner = "upgrade42"
reads = ["tool.probe"]

[unit."dnsmasq.service"]
owner = "external"
reads = ["core.lan"]
'''


def test_records_by_the_header_are_accepted():
    reg = owners.parse(GOOD)
    assert reg is not None


def test_the_data_field_of_a_state_record_is_required_and_may_be_empty():
    """`data` у записи `state` — выбор, а не умолчание: пустой перечень принят (ключей-данных нет), без поля —
    отказ с местом; у снятых ключей поля нет, как прежде."""
    reg = owners.parse(GOOD + '\n[state.st_peers]\nowner = "agent.peers"\nkeys = ["peer_at"]\ndata = []\n')
    assert reg.state_forms(table="st_peers", data=False) == ("peer_at",)
    assert reg.state_forms(data=True) == ("probe_at",)
    with pytest.raises(owners.OwnersError, match=r'\[state\."st_health"\]\.data'):
        owners.parse(GOOD.replace('data = ["probe_at"]\n', ''))


def test_the_shipped_state_records_all_name_their_data_keys():
    assert [n for n, r in SHIPPED["state"].items() if "data" not in r] == []


def test_retired_keys_are_accepted_without_a_writer():
    """Ключ, снятый выпуском 5.x, лежит в базах прежних 5.x до шага схемы — записи без владельца."""
    owners.parse(GOOD + '\n[retired.state]\nkeys = ["probe_old"]\n')


@pytest.mark.parametrize("text, what", [
    (GOOD + '\n[gadget.x]\nowner = "agent.health"\n', "неизвестный вид"),
    (GOOD.replace('backup = "out"\n', 'backup = "out"\ncolour = "red"\n', 1), "лишнее поле"),
    (GOOD.replace('owner = "agent.health"', 'owner = "Agent.Health"', 1), "владелец не по форме"),
    (GOOD.replace('owner = "agent.health"', 'owner = "agent"', 1), "владелец без модуля"),
    (GOOD.replace('backup = "out"', 'backup = "copy"', 1), "правило копии таблицы не из перечня"),
    (GOOD.replace('"probe_seen_*"', '"Probe-Seen"'), "ключ состояния не по форме"),
    (GOOD.replace('[state.st_health]', '[state.health]'), "таблица состояния не st_<модуль>"),
    (GOOD.replace('backup = "out"\n\n[conf', 'backup = "never"\n\n[conf'), "правило семейства не из перечня"),
    (GOOD.replace('data = ["probe_at"]', 'data = ["probe_x"]'), "ключ данных не из keys"),
    (GOOD.replace('part = "agent"', 'part = "agentx"'), "часть инструмента не из частей"),
    (GOOD.replace('part = "agent"', 'part = "cli"'), "класс клиента — не часть поставки"),
    (GOOD.replace('owner = "agent.settings"', 'owner = "external"'), "external не у юнита"),
    (GOOD.replace('reads = ["core.lan"]', 'reads = ["external"]'), "external — не читатель"),
    (GOOD.replace('[db.gadgets]\n', '[db.gadgets]\nrefs = { widget_id = "widgets" }\n'), "ссылки — в DDL, не в реестре"),
    (GOOD.replace('[db.gadgets]\n', '[db.gadgets]\nhistory = { at = "archived_at" }\n'), "история — в HISTORIES схемы"),
    (GOOD.replace('data = ["probe_at"]\n', ''), "запись state без поля data"),
    (GOOD.replace('clients = ["agent", "cli"]', 'clients = ["server"]'), "server — не класс клиента"),
    (GOOD.replace('[conf."agent/health.yaml"]', '[conf.""]'), "пустое имя ресурса"),
    (GOOD.replace('[db.widgets]\n', '[db.widgets]\nkeys = ["x"]\n'), "поле другого вида"),
    ("[db.widgets\nowner =", "не TOML"),
])
def test_a_record_out_of_the_header_is_refused(text, what):
    with pytest.raises(owners.OwnersError):
        owners.parse(text)
