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

[user."awg-guest"]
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

[state.st_mail]
owner = "agent.mail"
keys = ["email_check", "email_login"]
jrn = { email_check = "местное", "*" = "решение" }
replica = "in"
'''

STATE = '''
[state.st_slots]
owner = "agent.slots"
keys = ["gw_removed", "gwcfg_gen_N", "routing_gw_N_up_streak", "gwlink_own_lists"]
backup = { gw_removed = "current", gwlink_own_lists = "copy" }

[state.st_gw]
owner = "agent.gw"
keys = ["gwcfg_gen", "gwst_hi_*"]

[state.st_mail]
owner = "agent.mail"
keys = ["email_check", "email_login"]
jrn = { email_check = "местное", "*" = "решение" }
backup = { email_check = "reset", "*" = "copy" }
replica = "in"

[state.st_routing]
owner = "agent.routing"
keys = ["routing_active_gateway", "rt_src_bad2:*"]
replica = { routing_active_gateway = "in" }

[stateprefix."gw_"]
replica = "never"

[stateprefix."update_"]
replica = "never"
backup = "current"

[stateprefix."gw_join_"]
backup = "current"

[retired.state]
keys = ["routing_host_boot_at", "gwlink_ack_N", "rt_src_bad:*"]
backup = { routing_host_boot_at = "current" }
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


# ── ключи состояния ─────────────────────────────────────────────────────────

def test_state_key_is_found_by_its_real_name():
    """Настоящий ключ находит свою форму: точное имя, номер на месте `N`, хвост на месте `*`."""
    reg = _p(STATE)
    one = reg.find_state("gw_removed")
    assert (one.form, one.table, one.owner, one.retired) == ("gw_removed", "st_slots", "agent.slots", False)
    assert reg.find_state("gwcfg_gen_12").form == "gwcfg_gen_N" and reg.find_state("gwcfg_gen_12").table == "st_slots"
    assert reg.find_state("gwcfg_gen").table == "st_gw", "ключ шлюза без номера ушёл в слоты сервера"
    assert reg.find_state("routing_gw_29_up_streak").form == "routing_gw_N_up_streak"
    assert reg.find_state("gwst_hi_cpu").form == "gwst_hi_*"
    assert reg.find_state("rt_src_bad2:0a1b").table == "st_routing"
    for key in ("gwcfg_gen_", "gwcfg_gen_x", "gwcfg_gen_1_2", "routing_gw__up_streak", "gwst_hi_", "gw_remove",
                "gw_removed2", "xgw_removed", "nobody"):
        assert reg.find_state(key) is None, f"{key} нашёл чужую запись"


def test_state_fields_by_key_with_defaults():
    reg = _p(STATE)
    mail = reg.find_state("email_check")
    assert (mail.jrn, mail.backup, mail.replica) == ("местное", "reset", "in")
    login = reg.find_state("email_login")
    assert (login.jrn, login.backup, login.replica) == ("решение", "copy", "in")
    plain = reg.find_state("gwcfg_gen")
    assert (plain.jrn, plain.backup, plain.replica) == ("местное", "line", "out"), "не записано — первое значение поля"
    assert reg.find_state("routing_active_gateway").replica == "in" and reg.find_state("rt_src_bad2:x").replica == "out"


def test_state_lists_keep_the_order_of_the_file():
    """Перечни по полям идут в порядке записи: из них выводятся кортежи журнала, реплики и копий."""
    reg = _p(STATE)
    assert reg.state_forms(replica="in") == ("email_check", "email_login", "routing_active_gateway")
    assert reg.state_forms(jrn="решение") == ("email_login",)
    assert reg.state_forms(backup="current") == ("gw_removed", "routing_host_boot_at")
    assert reg.state_forms(backup="copy") == ("gwlink_own_lists", "email_login")
    assert reg.state_forms(table="st_gw") == ("gwcfg_gen", "gwst_hi_*")
    assert reg.state_forms(retired=True) == ("routing_host_boot_at", "gwlink_ack_N", "rt_src_bad:*")
    assert len(reg.state_forms()) == 13 and len(reg.state_forms(retired=False)) == 10
    assert reg.state_prefixes(replica="never") == ("gw_", "update_")
    assert reg.state_prefixes(backup="current") == ("update_", "gw_join_")
    assert [r.name for r in reg.of_kind("state")] == ["st_slots", "st_gw", "st_mail", "st_routing"]


def test_retired_keys_have_no_owner_and_are_found():
    reg = _p(STATE)
    gone = reg.find_state("gwlink_ack_4")
    assert gone.retired and gone.table == "" and gone.owner == "" and gone.replica == "out"
    assert reg.find_state("routing_host_boot_at").backup == "current"
    assert reg.find_state("rt_src_bad:0a1b").retired and not reg.find_state("rt_src_bad2:0a1b").retired


@pytest.mark.parametrize("text,needle", [
    ('[state.st_x]\nowner = "agent.x"\n', "keys"),
    ('[state.st_x]\nowner = "agent.x"\nkeys = []\n', "keys"),
    ('[state.st_x]\nowner = "agent.x"\nkeys = "a_b"\n', "keys"),
    ('[state.st_x]\nowner = "agent.x"\nkeys = ["A_b"]\n', "список имён"),
    ('[state.st_x]\nowner = "agent.x"\nkeys = ["a_*_b"]\n', "список имён"),
    ('[state.st_x]\nowner = "agent.x"\nkeys = ["a_b", "a_b"]\n', "повтор"),
    ('[state.slots]\nowner = "agent.x"\nkeys = ["a_b"]\n', "таблица состояния"),
    ('[state.st_x]\nkeys = ["a_b"]\n', "owner"),
    ('[state.st_x]\nowner = "agent.x"\nkeys = ["a_b"]\nclients = ["bot"]\n', "лишнее поле"),
    ('[state.st_x]\nowner = "agent.x"\nkeys = ["a_b"]\nreads = ["agent.x"]\n', "владелец читает и так"),
    ('[state.st_x]\nowner = "agent.x"\nkeys = ["a_b"]\njrn = "маска"\n', "jrn"),
    ('[state.st_x]\nowner = "agent.x"\nkeys = ["a_b"]\nbackup = "in"\n', "backup"),
    ('[state.st_x]\nowner = "agent.x"\nkeys = ["a_b"]\nreplica = "never"\n', "replica"),
    ('[state.st_x]\nowner = "agent.x"\nkeys = ["a_b"]\nreplica = { a_c = "in" }\n', "нет в keys"),
    ('[state.st_x]\nowner = "agent.x"\nkeys = ["a_b"]\nreplica = 1\n', "replica"),
    # уточнение у маски: по ней условие SQL не написать
    ('[state.st_x]\nowner = "agent.x"\nkeys = ["a_N"]\njrn = "решение"\n', "маск"),
    ('[state.st_x]\nowner = "agent.x"\nkeys = ["a_b", "a_*"]\nreplica = "in"\n', "маск"),
    # один ключ — один владелец
    ('[state.st_x]\nowner = "agent.x"\nkeys = ["a_b"]\n[state.st_y]\nowner = "agent.y"\nkeys = ["a_b"]\n', "дважды"),
    ('[state.st_x]\nowner = "agent.x"\nkeys = ["a_b"]\n[retired.state]\nkeys = ["a_b"]\n', "дважды"),
    ('[state.st_x]\nowner = "agent.x"\nkeys = ["a_N"]\n[state.st_y]\nowner = "agent.y"\nkeys = ["a_*"]\n', "один владелец"),
    ('[state.st_x]\nowner = "agent.x"\nkeys = ["a_N_b"]\n[retired.state]\nkeys = ["a_1_*"]\n', "один владелец"),
    # ключ под запретом реплики записан едущим
    ('[state.st_x]\nowner = "agent.x"\nkeys = ["gw_x"]\nreplica = "in"\n[stateprefix."gw_"]\nreplica = "never"\n',
     "не едет никогда"),
    ('[stateprefix."gw_"]\n', "правило"),
    ('[stateprefix."Gw_"]\nreplica = "never"\n', "начало"),
    ('[stateprefix."gw_"]\nreplica = "out"\n', "replica"),
    ('[stateprefix."gw_"]\nbackup = "copy"\n', "backup"),
    ('[stateprefix."gw_"]\nowner = "agent.x"\n', "лишнее поле"),
    ('[retired.db]\nkeys = ["a_b"]\n', "retired.state"),
    ('[retired.state]\nkeys = ["a_b"]\njrn = "решение"\n', "лишнее поле"),
    ('[retired.state]\nkeys = []\n', "keys"),
    ('[retired]\nstate = 1\n', "таблица"),
])
def test_state_records_not_of_form_are_refused(text, needle):
    _bad(text, needle)


def test_exact_state_key_wins_over_no_mask_and_two_forms_never_share_a_key():
    """Форма с номером и точное имя с цифрой в конце — разные записи только пока не совпали:
    совпали — отказ загрузки, а не «кто первый записан»."""
    reg = _p('[state.st_x]\nowner = "agent.x"\nkeys = ["a_N", "a_b"]\n')
    assert reg.find_state("a_7").form == "a_N" and reg.find_state("a_b").form == "a_b"
    _bad('[state.st_x]\nowner = "agent.x"\nkeys = ["a_N", "a_1"]\n', "пересекается")


def test_db_journal_class_is_a_known_word():
    _bad('[db.t]\nowner = "agent.a"\njrn = "решения"\n', "jrn")
    _bad('[db.t]\nowner = "agent.a"\njrn = { a = "решение", "*" = "важное" }\n', "jrn")
    reg = _p('[db.t]\nowner = "agent.a"\njrn = { a = "маска", "*" = "решение" }\nreplica = { pkg = "in", merge = "cur" }\n'
             '[db.u]\nowner = "agent.a"\njrn = "история"\nreplica = { pkg = "out", merge = "append" }\n')
    assert reg.tables("jrn", "история") == ("u",)
    assert reg.tables("replica", "cur", "merge") == ("t",) and reg.tables("replica", "out", "pkg") == ("u",)
    assert reg.tables("replica", "cur") == (), "поле-таблица сравнилось со строкой"


def test_db_rows_name_the_shared_rows_by_column_values():
    """Условие общих строк идёт в текст SQL литералами — поэтому форма строгая:
    имя колонки и значения только из строчных букв, цифр и подчёркивания."""
    reg = _p('[db.t]\nowner = "agent.a"\nrows = { provider = ["telegram"], kind = ["a_1", "b"] }\n'
             '[db.u]\nowner = "agent.a"\n')
    assert reg.rows("t") == {"provider": ("telegram",), "kind": ("a_1", "b")}
    assert reg.rows("u") == {} and reg.rows("нет такой") == {}, "без записи общие все строки"
    _bad('[db.t]\nowner = "agent.a"\nrows = "provider"\n', "rows")
    _bad('[db.t]\nowner = "agent.a"\nrows = { provider = [] }\n', "rows")
    _bad('[db.t]\nowner = "agent.a"\nrows = { provider = "telegram" }\n', "rows")
    _bad('[db.t]\nowner = "agent.a"\nrows = { provider = ["x OR 1"] }\n', "rows")
    _bad('[db.t]\nowner = "agent.a"\nrows = { provider = ["it\'s"] }\n', "rows")
    _bad('[db.t]\nowner = "agent.a"\nrows = { "a b" = ["x"] }\n', "rows")
    _bad('[db.t]\nowner = "agent.a"\nrows = { provider = ["a", "a"] }\n', "повтор")
    _bad('[file."/x"]\nowner = "core.a"\nrows = { a = ["b"] }\n', "лишнее поле")


def test_shipped_rows_keep_host_identities_and_admin_codes_at_home():
    owners.load.cache_clear()
    reg = owners.load()
    assert reg.rows("identities") == {"provider": ("telegram",)}
    assert reg.rows("claims") == {"purpose": ("profile", "holder")}
    assert reg.rows("participants") == {} and reg.rows("participant_roles") == {}
    assert "api_keys" in reg.tables("replica", "out", "pkg") and reg.find("db", "api_keys").data["jrn"] == "местное"


def test_shipped_registry_has_state_and_tables():
    owners.load.cache_clear()
    reg = owners.load()
    assert reg.find_state("gwlink_session_2").table == "st_slots"
    assert reg.find_state("rsv_out").owner == "agent.reserve"
    assert reg.find("db", "ui_state").owner == "bot" and reg.find_state("nav_history:100000001").owner == "bot"


def test_the_devices_may_read_the_migration_window_state_and_nobody_else():
    """Состояние окна переезда профилей читает слой устройств (видимость двойников в запросе списка):
    реестр называет это чтение, а не молчит о нём; прочим модулям ключ чужой."""
    owners.load.cache_clear()
    reg = owners.load()
    table = reg.find_state("migration_state").table
    assert reg.may_touch("agent.migration", "state", table)
    assert reg.may_touch("agent.devices", "state", table)
    assert not reg.may_touch("agent.users", "state", table)
    assert reg.find("state", table).reads == ("agent.devices",)
