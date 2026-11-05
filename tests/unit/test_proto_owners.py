"""Реестр владения (proto/owners.py, proto/owners.toml): формат записи,
поиск по маске, «вправе ли модуль называть ресурс», классы клиентов операций.

Цена ошибки: реестр, принимающий опечатку в поле (`clinets`), — операция,
открытая всем классам, хотя автор её сузил; владелец не по форме — сторож,
который не узнаёт модуль и пропускает чужой литерал; маска, побеждающая
точное имя или более длинную маску, — права гостя на интерфейс основы.
"""
import textwrap

import pytest

from awgbot.proto import owners
from awgbot.proto.owners import KINDS, OwnersError, parse

pytestmark = pytest.mark.unit


def _p(text):
    return parse(textwrap.dedent(text))


def _bad(text, needle=None):
    with pytest.raises(OwnersError) as ei:
        _p(text)
    if needle:
        assert needle in str(ei.value), str(ei.value)
    return ei.value


FULL = '''
[db.participants]
owner = "agent.identity"
reads = ["agent.access", "bot"]
jrn = "решение"
backup = "in"
replica = { where = "provider = 'telegram'" }

[file."/etc/amnezia/amneziawg/awg0.conf"]
owner = "core.iface"

[unit."awg-bot-guest.service"]
owner = "core.zone"

[nft."inet awg_bot_guard"]
owner = "core.fw.host"

[netns."awg-guest"]
owner = "core.zone"

[iface."awg-guest:*"]
owner = "core.zone"
grant.guest = ["iface.peers_put", "iface.show"]

[iface."awg-guest:main*"]
owner = "core.zone.main"

[conf."bot/display.yaml"]
owner = "bot"

[sock."/run/awg-agent/api.sock"]
owner = "agent"
reads = ["bot"]

[job."traffic_poll"]
owner = "agent.traffic"

[op."cfg.answer"]
owner = "agent.gw.cfg"
clients = ["bot", "cli"]

[op."cfg.ask"]
owner = "agent.gw.cfg"
clients = ["cli"]

[op."other.x"]
owner = "agent.other"
clients = ["bot"]

[tool."tools.firewall"]
part = "core"
'''


def test_every_kind_and_field_is_loaded():
    reg = _p(FULL)
    assert {r.kind for r in reg.records} == set(KINDS), "не каждый вид ресурса загрузился"
    db = reg.find("db", "participants")
    assert db.owner == "agent.identity" and db.part == "agent" and db.reads == ("agent.access", "bot")
    assert db.data == {"jrn": "решение", "backup": "in", "replica": {"where": "provider = 'telegram'"}}
    assert reg.find("iface", "awg-guest:*").grants == {"guest": ("iface.peers_put", "iface.show")}
    assert reg.find("op", "cfg.answer").clients == frozenset({"bot", "cli"})
    tool = reg.find("tool", "tools.firewall")
    assert tool.owner == "core" and tool.part == "core"
    assert len(reg.of_kind("op")) == 3


@pytest.mark.parametrize("kind,field", [(k, f) for k in KINDS for f in sorted(KINDS)
                                        if f not in KINDS[k] and f in ("reads", "grant", "clients", "jrn", "owner")]
                         + [("db", "clinets"), ("file", "jrn"), ("job", "reads"), ("op", "reads")])
def test_field_not_of_the_kind_is_refused(kind, field):
    """Поле, не положенное виду (и опечатка), — отказ загрузки, а не молчание."""
    body = 'part = "core"' if kind == "tool" else 'owner = "agent.x"'
    if kind == "op":
        body += '\nclients = ["bot"]'
    _bad(f'[{kind}."a.b"]\n{body}\n{field} = "x"\n', "лишнее поле")


def test_unknown_kind_and_not_a_table():
    _bad('[thing."x"]\nowner = "agent"\n', "неизвестный вид")
    _bad('db = 1\n')
    _bad('[db]\nx = 1\n', "таблица")


@pytest.mark.parametrize("owner", ["", "agent.", "Agent.x", "server.x", "agent.X", "agent.a.b.c.d.e", "agent-x",
                                   "core..fw", 5])
def test_owner_not_of_form_is_refused(owner):
    val = f'"{owner}"' if isinstance(owner, str) else owner
    _bad(f'[db.t]\nowner = {val}\n', "owner")


def test_owner_of_good_forms():
    for owner in ["core", "agent", "bot", "agent.a", "core.fw.host", "agent.a.b.c.d"]:
        assert _p(f'[db.t]\nowner = "{owner}"\n').find("db", "t").owner == owner


def test_reads_rules():
    _bad('[db.t]\nowner = "agent.a"\nreads = ["bot", "bot"]\n', "повтор")
    _bad('[db.t]\nowner = "agent.a"\nreads = ["agent.a"]\n', "владелец")
    _bad('[db.t]\nowner = "agent.a"\nreads = "bot"\n', "список")
    _bad('[db.t]\nowner = "agent.a"\nreads = ["Bot"]\n', "список")


def test_op_rules():
    """Операции нужны имя «модуль.метод» и непустой список классов."""
    _bad('[op."cfg.answer"]\nowner = "agent.gw"\n', "clients")
    _bad('[op."cfg.answer"]\nowner = "agent.gw"\nclients = []\n', "clients")
    _bad('[op."answer"]\nowner = "agent.gw"\nclients = ["bot"]\n', "модуль.метод")
    _bad('[op."cfg.answer"]\nowner = "agent.gw"\nclients = ["bot", "bot"]\n', "повтор")
    _bad('[op."cfg.answer"]\nowner = "agent.gw"\nclients = ["Bot"]\n')


@pytest.mark.parametrize("part", ['"server"', '"agent.x"', "1", '""'])
def test_tool_part_must_be_a_part(part):
    _bad(f'[tool."tools.x"]\npart = {part}\n', "part")


def test_tool_without_part():
    _bad('[tool."tools.x"]\n', "part")


def test_grant_rules():
    _bad('[iface."x"]\nowner = "core.zone"\ngrant = ["a.b"]\n', "grant")
    _bad('[iface."x"]\nowner = "core.zone"\ngrant.Guest = ["a.b"]\n', "класс")
    _bad('[iface."x"]\nowner = "core.zone"\ngrant.guest = ["show"]\n')


def test_db_data_fields_are_string_or_table():
    _bad('[db.t]\nowner = "agent.a"\njrn = 1\n', "jrn")
    _bad('[db.t]\nowner = "agent.a"\nbackup = ["a"]\n', "backup")


def test_blank_resource_name_is_refused():
    _bad('[file." /x"]\nowner = "core.a"\n', "пустое имя")
    _bad('[file.""]\nowner = "core.a"\n', "пустое имя")


def test_not_toml():
    _bad("[db.t\nowner=", "не TOML")


def test_find_exact_then_longest_mask():
    """Точное имя выигрывает у маски, из масок — самая длинная."""
    reg = _p(FULL + '\n[iface."awg-guest:main"]\nowner = "core.exact"\n')
    assert reg.find("iface", "awg-guest:main").owner == "core.exact"
    assert reg.find("iface", "awg-guest:main2").owner == "core.zone.main"
    assert reg.find("iface", "awg-guest:slot1").owner == "core.zone"
    assert reg.find("iface", "awg0") is None
    assert reg.find("file", "/etc/other") is None
    assert reg.find("unit", "awg-bot-guest.service2") is None, "имя без маски сработало как префикс"


def test_may_touch():
    reg = _p(FULL)
    assert reg.may_touch("agent.identity", "db", "participants")              # владелец
    assert reg.may_touch("agent.identity.store", "db", "participants")        # его подмодуль
    assert reg.may_touch("agent.access", "db", "participants")                # reads
    assert reg.may_touch("bot", "db", "participants")
    assert reg.may_touch("bot.ui", "db", "participants")                      # подмодуль читающего
    assert not reg.may_touch("agent.identityx", "db", "participants"), "префикс без точки — чужой модуль"
    assert not reg.may_touch("agent", "db", "participants"), "часть целиком — не владелец модуля"
    assert not reg.may_touch("core.iface", "db", "participants")
    assert not reg.may_touch("agent.identity", "db", "nobody")                 # ресурса нет
    assert reg.may_touch("core.zone", "iface", "awg-guest:slot3")


def test_op_clients_for_dispatcher():
    reg = _p(FULL)
    assert reg.op_clients("cfg") == {"cfg.answer": frozenset({"bot", "cli"}), "cfg.ask": frozenset({"cli"})}
    assert reg.op_clients("cf") == {}, "модуль-префикс получил чужие операции"
    assert reg.op_clients("other") == {"other.x": frozenset({"bot"})}


def test_shipped_registry_loads():
    """Файл поставки читается без ошибок формата — им пользуются сторожа и права."""
    owners.load.cache_clear()
    reg = owners.load()
    assert isinstance(reg.records, tuple)
    for r in reg.records:
        assert r.kind in KINDS
    assert owners.PATH.name == "owners.toml" and owners.PATH.is_file()


def test_op_clients_takes_only_ops_of_exactly_that_module():
    """`gw` — не `gw.cfg`: классы операций подмодуля не уходят модулю-родителю."""
    reg = _p('[op."gw.cfg.answer"]\nowner = "agent.gw"\nclients = ["cli"]\n'
             '[op."gw.status"]\nowner = "agent.gw"\nclients = ["bot"]\n')
    assert reg.op_clients("gw") == {"gw.status": frozenset({"bot"})}
    assert reg.op_clients("gw.cfg") == {"gw.cfg.answer": frozenset({"cli"})}


@pytest.mark.parametrize("cls", ["server", "link"])
def test_server_and_link_are_not_client_classes(cls):
    """Сервер для шлюза не клиент API и канал — не транспорт: таких классов нет ни в
    `clients`, ни в `grant`."""
    _bad(f'[op."cfg.answer"]\nowner = "agent.gw"\nclients = ["bot", "{cls}"]\n', cls)
    _bad(f'[iface."x"]\nowner = "core.zone"\ngrant.{cls} = ["iface.show"]\n', cls)


def test_two_masks_of_equal_length_are_an_error_on_find():
    """Две маски одной длины подходят к имени — у ресурса два владельца: отказ, а
    не случайный выбор."""
    reg = _p('[iface."awg-*-a"]\nowner = "core.zone"\n[iface."awg-b-*"]\nowner = "core.iface"\n')
    with pytest.raises(OwnersError):
        reg.find("iface", "awg-b-a")
    assert reg.find("iface", "awg-c-a").owner == "core.zone"
