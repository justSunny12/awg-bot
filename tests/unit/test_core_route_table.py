"""Таблица транзита core/route (table.py): образ, текст операции nft, разбор ядра.

Цена ошибки: текст операции, который стирает набор назначений, — наученные
резолвером адреса пропадают, и до истечения записей в кэшах устройств трафик
профиля идёт мимо шлюза. Удаление набора раньше сброса правил — вся операция
отвергнута ядром, профиль не снимается и ничего нового не встаёт. Имя набора,
не прошедшее проверку, — чужая команда nft от root. Сверка, которая видит
расхождение там, где его нет (состав набора назначений), — таблица
переставляется каждую минуту; сверка, которая не видит настоящего (снятый
переход, чужой адрес в наборе устройств), — маркировка выключена молча.
"""
import itertools
import json

import pytest

from awgbot.core.route import table
from awgbot.core.route.table import Image, View, parse, render, render_add

pytestmark = pytest.mark.unit

T = "inet awg_bot_route"


def _full():
    """Образцовый образ: профиль 2 с правилом, переход, подрезка на линке."""
    return (Image().with_dst("vpn_u2").with_src("rt_src_u2", ["10.8.1.6", "10.8.1.5"])
            .with_rules([("rt_src_u2", "vpn_u2")], 1).with_hooks(["10.8.1.0/24"]).with_clamp("awglink"))


# ── правки образа ────────────────────────────────────────────────────────────
def test_every_edit_returns_the_same_object_when_nothing_changes():
    """«Тот же объект» — признак, по которому команда не трогает хост: новый
    объект с тем же содержимым здесь означал бы лишнюю операцию ядра."""
    image = _full()
    assert image.with_dst("vpn_u2") is image
    assert image.with_src("rt_src_u2", ["10.8.1.5", "10.8.1.6", "10.8.1.5"]) is image, "тот же состав в ином порядке"
    assert image.without("vpn_u9") is image
    assert image.with_rules([("rt_src_u2", "vpn_u2"), ("rt_src_u2", "vpn_u2")], 1) is image
    assert image.with_hooks(["10.8.1.0/24", "10.8.1.0/24"]) is image
    assert image.with_clamp("awglink") is image


def test_edits_do_not_touch_the_original_image():
    """Образ принятого не меняется правкой: отказ применения оставляет его прежним."""
    image = _full()
    image.with_src("rt_src_u2", ["10.8.1.9"])
    image.with_dst("rt_src_u2")
    image.without("vpn_u2")
    assert image == _full(), image


def test_with_dst_adds_sorted_names():
    image = Image().with_dst("vpn_u7").with_dst("vpn_u2").with_dst("vpn_u10")
    assert image.dst == ("vpn_u10", "vpn_u2", "vpn_u7"), image.dst


def test_set_is_never_both_kinds_dst_takes_it_from_src():
    image = Image().with_src("s1", ["10.0.0.1"]).with_dst("s1")
    assert image.dst == ("s1",) and "s1" not in image.src, image


def test_set_is_never_both_kinds_src_takes_it_from_dst():
    image = Image().with_dst("s1").with_dst("s2").with_src("s1", [])
    assert image.dst == ("s2",) and image.src == {"s1": ()}, image


def test_src_with_the_same_members_but_other_kind_is_a_change():
    """Набор назначений «переделан» в набор устройств с пустым составом — это
    правка, а не «тот же образ»."""
    image = Image().with_dst("s1")
    assert image.with_src("s1", []) is not image


def test_src_members_sorted_by_value_without_repeats():
    image = Image().with_src("s", ["10.0.0.10", "10.0.0.9", "10.0.0.9", "9.0.0.1"])
    assert image.src["s"] == ("9.0.0.1", "10.0.0.9", "10.0.0.10"), "строкой 10.0.0.10 раньше 10.0.0.9"


@pytest.mark.parametrize("bad", ["10.0.0", "10.0.0.256", "10.0.0.0/24", "fd00::1", "1.2.3.4; flush ruleset", ""])
def test_src_refuses_a_non_address(bad):
    with pytest.raises(ValueError):
        Image().with_src("s", ["10.0.0.1", bad])


def test_without_removes_either_kind():
    image = _full()
    assert "vpn_u2" not in image.without("vpn_u2").dst
    assert "rt_src_u2" not in image.without("rt_src_u2").src


def test_rules_keep_their_order_and_collapse_repeats():
    image = Image().with_rules([("b", "y"), ("a", "x"), ("b", "y"), ("c", "z")], 1)
    assert image.rules == (("b", "y"), ("a", "x"), ("c", "z")), image.rules


def test_rules_with_another_mark_are_a_change():
    image = Image().with_rules([("a", "x")], 1)
    other = image.with_rules([("a", "x")], 4)
    assert other is not image and other.mark == 4


def test_hooks_sorted_by_value_without_repeats():
    image = Image().with_hooks(["10.9.0.0/16", "10.8.1.0/24", "10.8.1.0/24", "9.0.0.0/8"])
    assert image.hooks == ("9.0.0.0/8", "10.8.1.0/24", "10.9.0.0/16"), image.hooks


def test_hooks_refuse_a_subnet_with_host_bits():
    with pytest.raises(ValueError):
        Image().with_hooks(["10.8.1.5/24"])


def test_clamps_sorted_without_repeats():
    image = Image().with_clamp("awglink2").with_clamp("awglink").with_clamp("awglink2")
    assert image.clamps == ("awglink", "awglink2"), image.clamps


# ── problem и uses ───────────────────────────────────────────────────────────
def test_problem_of_a_good_image_is_none():
    assert _full().problem() is None
    assert Image().problem() is None


@pytest.mark.parametrize("rule, why", [
    (("rt_src_u9", "vpn_u2"), "rule_src"),          # набора устройств нет
    (("vpn_u2", "vpn_u2"), "rule_src"),             # набор назначений на месте устройств
    (("rt_src_u2", "vpn_u9"), "rule_dst"),          # набора назначений нет
    (("rt_src_u2", "rt_src_u2"), "rule_dst"),       # набор устройств на месте назначений
])
def test_problem_names_a_rule_on_a_missing_or_wrong_kind_set(rule, why):
    image = _full().with_rules([("rt_src_u2", "vpn_u2"), rule], 1)
    assert image.problem() == why, image.problem()


def test_uses_sees_both_sides_of_a_rule():
    image = _full()
    assert image.uses("vpn_u2") and image.uses("rt_src_u2")
    assert not image.uses("vpn_u7")


# ── хранение ─────────────────────────────────────────────────────────────────
def test_body_round_trips_through_json():
    image = _full().with_dst("vpn_u7").with_src("rt_src_u7", [])
    body = json.loads(json.dumps(image.body()))
    assert Image.of(body) == image, body


def test_empty_image_round_trips():
    assert Image.of(json.loads(json.dumps(Image().body()))) == Image()


def _body(**over):
    body = _full().body()
    body.update(over)
    return body


def _without(key):
    body = _full().body()
    del body[key]
    return body


@pytest.mark.parametrize("body", [
    None, [], "image", 7,
    *[_without(k) for k in ("mark", "dst", "src", "rules", "hooks", "clamps")],
    _body(dst=["vpn u2"]), _body(dst=["2vpn"]), _body(dst=["vpn_u2;flush"]), _body(dst=["a" * 32]),
    _body(dst=["mark"]), _body(dst=["set"]), _body(dst=["rt_marking"]),
    _body(src={"rt src": ["10.8.1.5"]}), _body(src={"chain": []}),
    _body(src={"rt_src_u2": ["10.8.1.256"]}), _body(src={"rt_src_u2": "10.8.1.5"}),
    _body(src=["rt_src_u2"]),
    _body(mark=0), _body(mark=-1), _body(mark="x"),
    _body(hooks=["10.8.1.5/24"]), _body(hooks=["not-a-net"]),
    _body(clamps=["awg link"]), _body(clamps=["x" * 16]), _body(clamps=['awg"x']),
    _body(rules=[["rt_src_u2"]]), _body(rules=5),
])
def test_image_of_refuses_every_broken_shape(body):
    """Испорченный файл принятого — `ValueError`, и core считает образа нет,
    а не ставит в ядро то, что из него получилось бы."""
    with pytest.raises(ValueError):
        Image.of(body)


@pytest.mark.parametrize("rules", [[["rt src", "vpn_u2"]], [["rt_src_u2", "vpn_u2 }; flush ruleset; {"]],
                                   [["rt_src_u2", "set"]]])
def test_image_of_refuses_a_rule_with_a_name_out_of_shape(rules):
    """Имя в правиле идёт в текст операции так же, как имя набора: правило из
    испорченного файла с именем не по форме — чужая строка nft от root при
    старте core. Образ с ним не по форме так же, как с таким именем набора."""
    with pytest.raises(ValueError):
        Image.of(_body(rules=rules))


# ── текст операции ───────────────────────────────────────────────────────────
FULL_TEXT = (
    f"add table {T}\n"
    f"add set {T} vpn_u2 {{ type ipv4_addr; }}\n"
    f"add set {T} rt_src_u2 {{ type ipv4_addr; }}\n"
    f"flush set {T} rt_src_u2\n"
    f"add element {T} rt_src_u2 {{ 10.8.1.5, 10.8.1.6 }}\n"
    f"add chain {T} rt_marking\n"
    f"flush chain {T} rt_marking\n"
    f"add rule {T} rt_marking ip saddr @rt_src_u2 ip daddr @vpn_u2 meta mark set meta mark or 0x1\n"
    f"add chain {T} prerouting {{ type filter hook prerouting priority mangle; policy accept; }}\n"
    f"flush chain {T} prerouting\n"
    f"add rule {T} prerouting ip saddr 10.8.1.0/24 jump rt_marking\n"
    f"add chain {T} forward {{ type filter hook forward priority mangle; policy accept; }}\n"
    f"flush chain {T} forward\n"
    f'add rule {T} forward oifname "awglink" tcp flags syn / syn,rst tcp option maxseg size set rt mtu\n'
)

EMPTY_TEXT = (
    f"add table {T}\n"
    f"add chain {T} rt_marking\n"
    f"flush chain {T} rt_marking\n"
    f"add chain {T} prerouting {{ type filter hook prerouting priority mangle; policy accept; }}\n"
    f"flush chain {T} prerouting\n"
    f"add chain {T} forward {{ type filter hook forward priority mangle; policy accept; }}\n"
    f"flush chain {T} forward\n"
)


def test_render_of_the_sample_image_line_for_line():
    got = render(_full())
    assert got == FULL_TEXT, got
    assert got.isascii()


def test_render_of_the_empty_image_is_the_table_and_empty_chains():
    assert render(Image()) == EMPTY_TEXT, render(Image())


def test_dst_set_is_only_created_never_flushed_or_filled():
    """Набор назначений хранит наученное резолвером: `flush` или запись его
    состава стерли бы адреса, которые резолвер из кэша не вернёт."""
    lines = render(_full().with_dst("vpn_u7")).splitlines()
    about = [ln for ln in lines if " vpn_u7" in ln or " vpn_u2 " in ln or ln.endswith(" vpn_u2")]
    assert about == [f"add set {T} vpn_u2 {{ type ipv4_addr; }}", f"add set {T} vpn_u7 {{ type ipv4_addr; }}"], about


def test_empty_src_set_is_created_and_flushed_without_an_element_line():
    """Пустые скобки `{ }` nft не примет — строки элементов нет совсем."""
    lines = render(Image().with_src("rt_src_u7", [])).splitlines()
    assert [ln for ln in lines if "rt_src_u7" in ln] == [f"add set {T} rt_src_u7 {{ type ipv4_addr; }}",
                                                         f"flush set {T} rt_src_u7"], lines
    assert not any(ln.startswith("add element") for ln in lines)


def test_sets_missing_from_the_image_are_deleted_last_and_only_names_of_shape():
    """Лишние наборы — последними строками, когда правила на них уже сброшены;
    из того, что стоит в ядре, удаляются только имена по форме: строка ядра
    не становится командой."""
    have = ["vpn_u2", "rt_src_u2", "vpn_old", "rt_src_old", "bad name", "set", "x;flush ruleset"]
    lines = render(_full(), have=have).splitlines()
    assert lines[:len(FULL_TEXT.splitlines())] == FULL_TEXT.splitlines(), "лишние наборы сдвинули основную часть"
    assert lines[len(FULL_TEXT.splitlines()):] == [f"delete set {T} rt_src_old", f"delete set {T} vpn_old"], lines
    assert not any(ln.startswith("delete") for ln in lines[:-2])


def test_no_hooks_means_no_rules_in_prerouting():
    text = render(_full().with_hooks([]))
    assert "jump rt_marking" not in text
    assert f"flush chain {T} prerouting\n" in text, "без переходов цепочка не сброшена — прежние остались бы"


def test_render_is_stable_and_does_not_depend_on_input_order():
    """Один образ — один текст: сверка и повтор не порождают «новой» операции."""
    edits = [lambda i: i.with_dst("vpn_u2"), lambda i: i.with_dst("vpn_u7"),
             lambda i: i.with_src("rt_src_u2", ["10.8.1.6", "10.8.1.5"]),
             lambda i: i.with_src("rt_src_u7", ["10.8.1.70"]), lambda i: i.with_clamp("awglink2"),
             lambda i: i.with_clamp("awglink"), lambda i: i.with_hooks(["10.9.0.0/24", "10.8.1.0/24"])]
    texts = set()
    for order in itertools.permutations(edits):
        image = Image()
        for edit in order:
            image = edit(image)
        image = image.with_rules([("rt_src_u2", "vpn_u2"), ("rt_src_u7", "vpn_u7")], 1)
        texts.add(render(image, have=["vpn_old", "rt_src_u2"]))
        texts.add(render(image, have=["rt_src_u2", "vpn_old"]))
    assert len(texts) == 1, f"текстов {len(texts)}"


def test_rule_mark_is_written_in_hex():
    text = render(_full().with_rules([("rt_src_u2", "vpn_u2")], 0x40))
    assert "meta mark set meta mark or 0x40\n" in text, text


def test_chain_names_are_hooks_or_carry_an_underscore():
    """Сторож имён цепочек: слов с подчерком в языке правил nft нет ни в одной
    версии, а `mark` в нём занято — цепочка с таким именем ломает операцию
    целиком на одной из версий. Новая цепочка без подчерка — повод подумать."""
    chains = [ln.split()[4] for ln in render(_full()).splitlines() if ln.startswith("add chain")]
    assert chains, "в тексте нет цепочек"
    bad = [c for c in chains if c not in {"prerouting", "forward"} and "_" not in c]
    assert bad == [], bad
    assert "_" in table.MARKING and table.MARKING != "mark"


def test_render_add_sorts_and_dedupes_and_empty_is_nothing():
    assert render_add("vpn_u2", ["10.0.0.10", "10.0.0.9", "10.0.0.9"]) == \
        f"add element {T} vpn_u2 {{ 10.0.0.9, 10.0.0.10 }}\n"
    assert render_add("vpn_u2", []) == "", "пустые скобки nft не примет"


def test_render_add_refuses_a_non_address():
    with pytest.raises(ValueError):
        render_add("vpn_u2", ["10.0.0.1 }; flush ruleset; {"])


# ── разбор ответа ядра ───────────────────────────────────────────────────────
def _m(left, right, op="=="):
    return {"match": {"op": op, "left": left, "right": right}}


SADDR = {"payload": {"protocol": "ip", "field": "saddr"}}
DADDR = {"payload": {"protocol": "ip", "field": "daddr"}}
BASE = {"family": "inet", "table": "awg_bot_route"}


def _rule(chain, *expr):
    return {"rule": {**BASE, "chain": chain, "handle": 9, "expr": list(expr)}}


def _kernel_json(*extra):
    """Ответ `nft -j list table inet awg_bot_route` в форме настоящего nft."""
    items = [
        {"metainfo": {"version": "1.1.3", "release_name": "Commodore Bullmoose #4", "json_schema_version": 1}},
        {"table": {"family": "inet", "name": "awg_bot_route", "handle": 3}},
        {"set": {**BASE, "name": "vpn_u2", "type": "ipv4_addr", "handle": 1,
                 "elem": ["198.51.100.51", "198.51.100.7", "198.51.100.50"]}},
        {"set": {**BASE, "name": "rt_src_u2", "type": "ipv4_addr", "handle": 2, "elem": ["10.8.1.6", "10.8.1.5"]}},
        {"set": {**BASE, "name": "rt_src_u7", "type": "ipv4_addr", "handle": 4}},
        {"chain": {**BASE, "name": "rt_marking", "handle": 5}},
        {"chain": {**BASE, "name": "prerouting", "handle": 6, "type": "filter", "hook": "prerouting",
                   "prio": -150, "policy": "accept"}},
        _rule("rt_marking", _m(SADDR, "@rt_src_u2"), _m(DADDR, "@vpn_u2"),
              {"mangle": {"key": {"meta": {"key": "mark"}}, "value": {"|": [{"meta": {"key": "mark"}}, 1]}}}),
        _rule("prerouting", _m(SADDR, {"prefix": {"addr": "10.8.1.0", "len": 24}}), {"jump": {"target": "rt_marking"}}),
        _rule("prerouting", _m(SADDR, "10.9.0.5"), {"jump": {"target": "rt_marking"}}),
        _rule("forward", _m({"meta": {"key": "oifname"}}, "awglink"),
              _m({"&": [{"payload": {"protocol": "tcp", "field": "flags"}}, {"|": ["syn", "rst"]}]}, "syn"),
              {"mangle": {"key": {"tcp option": {"name": "maxseg", "field": "size"}}, "value": {"rt": {"key": "mtu"}}}}),
        *extra,
    ]
    return json.dumps({"nftables": items})


def test_parse_reads_sets_rule_count_hooks_and_clamps():
    view = parse(_kernel_json())
    assert view.sets == {"vpn_u2": ("198.51.100.7", "198.51.100.50", "198.51.100.51"),
                         "rt_src_u2": ("10.8.1.5", "10.8.1.6"), "rt_src_u7": ()}, view.sets
    assert view.rules == 1
    assert view.hooks == ("10.8.1.0/24", "10.9.0.5/32"), "подсеть /32 nft печатает одиночным адресом"
    assert view.clamps == ("awglink",)


def test_foreign_rules_in_our_chains_do_not_break_parsing():
    """Правило, вставленное руками (счётчик, вход по интерфейсу, назначение
    подсетью), — не переход и не подрезка, но и не повод отказать разбором."""
    view = parse(_kernel_json(
        _rule("prerouting", {"counter": {"packets": 0, "bytes": 0}}),
        _rule("prerouting", _m(DADDR, {"prefix": {"addr": "10.0.0.0", "len": 8}}), {"accept": None}),
        _rule("prerouting", _m(SADDR, "@rt_src_u2"), {"accept": None}),
        _rule("forward", _m({"meta": {"key": "iifname"}}, "eth0"), {"accept": None}),
        _rule("forward", "не словарь"),
        {"set": {**BASE, "name": "vpn_u9", "type": "ipv4_addr", "handle": 8,
                 "elem": ["198.51.100.9", {"prefix": {"addr": "203.0.113.0", "len": 24}}]}},
    ))
    assert view.hooks == ("10.8.1.0/24", "10.9.0.5/32"), view.hooks
    assert view.clamps == ("awglink",), view.clamps
    assert view.rules == 1
    assert view.sets["vpn_u9"] == ("198.51.100.9",), "подсеть в наборе адресов — не адрес"


def test_parse_of_an_empty_table():
    view = parse(json.dumps({"nftables": [{"metainfo": {"json_schema_version": 1}},
                                          {"table": {"family": "inet", "name": "awg_bot_route", "handle": 1}}]}))
    assert view == View({}, 0, (), ()), view


@pytest.mark.parametrize("out", ["garbage", "", "[]", '{"nftables": 5}', '{"other": []}', '{"nftables": [5]}',
                                 json.dumps({"nftables": [{"set": {"elem": []}}]}),
                                 json.dumps({"nftables": [{"rule": {"expr": []}}]}),
                                 json.dumps({"nftables": [{"set": {"name": "s", "elem": ["10.0.0.x"]}}]})])
def test_parse_of_output_out_of_shape_is_value_error(out):
    with pytest.raises(ValueError):
        parse(out)


# ── сверка ───────────────────────────────────────────────────────────────────
def _view(**over):
    base = dict(sets={"vpn_u2": ("198.51.100.7",), "rt_src_u2": ("10.8.1.5", "10.8.1.6")}, rules=1,
                hooks=("10.8.1.0/24",), clamps=("awglink",))
    base.update(over)
    return View(**base)


def test_view_matching_the_image_does_not_differ():
    assert not _view().differs(_full())


def test_dst_members_are_not_compared():
    """Состав набора назначений ведёт резолвер: пустой, другой — не расхождение."""
    assert not _view(sets={"vpn_u2": (), "rt_src_u2": ("10.8.1.5", "10.8.1.6")}).differs(_full())
    assert not _view(sets={"vpn_u2": ("1.1.1.1", "2.2.2.2"), "rt_src_u2": ("10.8.1.5", "10.8.1.6")}).differs(_full())


@pytest.mark.parametrize("over", [
    {"sets": {"rt_src_u2": ("10.8.1.5", "10.8.1.6")}},                                  # нет набора назначений
    {"sets": {"vpn_u2": ()}},                                                           # нет набора устройств
    {"sets": {"vpn_u2": (), "rt_src_u2": ("10.8.1.5",)}},                               # устройство пропало
    {"sets": {"vpn_u2": (), "rt_src_u2": ("10.8.1.5", "10.8.1.6", "10.8.1.200")}},      # чужое устройство
    {"rules": 0}, {"rules": 2},
    {"hooks": ()}, {"hooks": ("10.8.1.0/24", "10.9.0.0/24")},
    {"clamps": ()}, {"clamps": ("awglink", "eth0")},
], ids=["dst-missing", "src-missing", "src-short", "src-extra", "rules-0", "rules-2",
        "hooks-gone", "hooks-extra", "clamps-gone", "clamps-extra"])
def test_each_structural_difference_is_seen(over):
    assert _view(**over).differs(_full()), over


# ── имена ────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("name", ["vpn_u2", "rt_src_u2", "a", "A1", "x" * 31, "vpn_U_9"])
def test_good_set_names(name):
    assert table.is_name(name)


@pytest.mark.parametrize("name", ["", "2vpn", "_vpn", "vpn-u2", "vpn u2", "x" * 32, "vpn;", "vpn\n", "впн",
                                  "mark", "set", "map", "chain", "table", "flush", "delete", "rt_marking",
                                  "prerouting", "forward", "ip", "meta"])
def test_bad_set_names(name):
    assert not table.is_name(name), name


@pytest.mark.parametrize("link", ["awglink", "awg-gw1", "eth0.100", "a", "x" * 15, "0link"])
def test_good_links(link):
    assert table.is_link(link)


@pytest.mark.parametrize("link", ["", "x" * 16, "awg link", 'awg"', "-awg", ".awg", "awg;", "awg\n", "линк"])
def test_bad_links(link):
    assert not table.is_link(link), link


# ── образ из ядра (для того, кто своего образа не хранит) ───────────────────
@pytest.mark.parametrize("rules", [[["rt_src_u2", "vpn_u9"]], [["rt_src_u9", "vpn_u2"]], [["vpn_u2", "rt_src_u2"]]],
                         ids=["dst-missing", "src-missing", "kinds-swapped"])
def test_image_of_refuses_a_rule_on_a_set_it_does_not_hold(rules):
    """Правило на набор, которого в образе нет (или не того вида), ядро не
    примет: такой образ в файле принятого — отказ всей операции старта core, и
    таблица транзита не встала бы вовсе. Образ не по форме."""
    with pytest.raises(ValueError):
        Image.of(_body(rules=rules))


def _layout():
    """Образ новой раскладки: общий набор на всех включённых, свои наборы у двух
    профилей с личным списком, переход, подрезки на двух линках."""
    return (Image().with_dst("vpn_base").with_dst("vpn_u2").with_dst("vpn_u7")
            .with_src("rt_src", ["10.8.1.5", "10.8.1.6", "10.8.1.9"])
            .with_src("rt_src_u2", ["10.8.1.5"]).with_src("rt_src_u7", [])
            .with_rules([("rt_src", "vpn_base"), ("rt_src_u2", "vpn_u2"), ("rt_src_u7", "vpn_u7")], 1)
            .with_hooks(["10.8.1.0/24", "10.9.0.0/24"]).with_clamp("awglink").with_clamp("awglink2"))


def _through_the_kernel(image, learn=()):
    """Образ — текстом операции в подставное ядро, оттуда — ответом `nft -j list`
    в разбор: то, что увидит гость, перечитав таблицу после перезапуска."""
    from tests.corekit import NFT_LOAD, ROUTE_LIST, FakeHost, RouteKernel
    host = FakeHost()
    kernel = RouteKernel(host)
    host.run(NFT_LOAD, timeout=5, stdin=render(image).encode("ascii"))
    for name, addrs in learn:
        kernel.learn(name, *addrs)
    return parse(host.run(ROUTE_LIST, timeout=5).out)


@pytest.mark.parametrize("image", [_full(), _layout(), _layout().with_hooks([]), Image().with_dst("vpn_base")],
                         ids=["sample", "layout", "marking-off", "dst-only"])
def test_the_image_read_back_from_the_kernel_is_the_image_that_was_put(image):
    """Гость образа на диске не хранит и после перезапуска берёт его из ядра:
    образ не тот — первая же правка переставила бы таблицу не так (набор
    устройств принят за набор назначений — состав не тот, правило потеряно —
    профиль не метится)."""
    view = _through_the_kernel(image, learn=[(n, ["198.51.100.7"]) for n in image.dst])
    assert view.image(image.mark) == image, view
    assert not view.differs(image), "прочитанное с ядра расходится с тем же образом"


def test_pairs_name_the_sets_of_each_marking_rule_in_order():
    view = _through_the_kernel(_layout())
    assert view.pairs == (("rt_src", "vpn_base"), ("rt_src_u2", "vpn_u2"), ("rt_src_u7", "vpn_u7")), view.pairs
    assert view.rules == 3


def test_a_set_outside_every_rule_is_read_as_a_destination_set():
    """Набор, на который не ссылается ни одно правило, по ядру не отличить:
    считается набором назначений — его состав не трогается (стереть наученное
    хуже, чем один раз переписать набор устройств); первая же запись состава
    делает его набором устройств."""
    image = Image().with_dst("vpn_base").with_src("rt_src_u4", ["10.8.1.4"])
    read = _through_the_kernel(image).image(1)
    assert read.dst == ("rt_src_u4", "vpn_base") and dict(read.src) == {}, read
    again = read.with_src("rt_src_u4", ["10.8.1.4"])
    assert again.src == {"rt_src_u4": ("10.8.1.4",)} and again.dst == ("vpn_base",), again


def test_the_image_from_the_kernel_takes_the_mark_it_is_given():
    """Бит метки ядро в образ не возвращает так, как его ждёт сверка: образ
    берёт тот, что назвал вызывающий, — иначе первая правка правил сочла бы
    метку изменившейся и переставила таблицу."""
    view = _through_the_kernel(_full())
    assert view.image(4).mark == 4 and view.image(4).rules == (("rt_src_u2", "vpn_u2"),)


def test_the_image_from_the_kernel_drops_names_out_of_shape():
    """Набор с именем не по форме (поставлен руками) в образ не идёт: имя
    вошло бы в текст следующей операции."""
    view = View(sets={"vpn_base": (), "mark": (), "rt_src": ("10.8.1.5",)}, rules=1, hooks=(), clamps=("awg link",),
                pairs=(("rt_src", "vpn_base"),))
    image = view.image(1)
    assert image.dst == ("vpn_base",) and set(image.src) == {"rt_src"} and image.clamps == (), image
    assert image.problem() is None


# ── образ не принимает имён не по форме, кто бы его ни правил ────────────────
# Имена наборов и линков идут в текст операции nft. Core проверяет их на входе
# команды, а гость (свой nft в зоне) берёт имена из базы второй стороны пары:
# у него проверка — только в самом образе. Имя с кавычкой и «;» — свои команды
# nft в той же операции.
BAD_NAMES = ['vpn_u2"; flush ruleset; "', "vpn u2", "", "1vpn", "set", "a" * 32]
BAD_LINKS = ['awglink"; flush ruleset', "awg link", "", "-awg", "a" * 16, "awg/0"]


@pytest.mark.parametrize("name", BAD_NAMES)
def test_with_dst_and_with_src_refuse_a_name_out_of_shape(name):
    with pytest.raises(ValueError):
        Image().with_dst(name)
    with pytest.raises(ValueError):
        Image().with_src(name, ["10.8.1.5"])


@pytest.mark.parametrize("name", BAD_NAMES)
@pytest.mark.parametrize("side", ["src", "dst"])
def test_with_rules_refuses_a_name_out_of_shape_on_either_side(name, side):
    pair = (name, "vpn_u2") if side == "src" else ("rt_src_u2", name)
    with pytest.raises(ValueError):
        Image().with_rules([pair], 1)


@pytest.mark.parametrize("mark", [0, -1, 0x80000000, 1 << 40])
def test_with_rules_refuses_a_mark_out_of_range(mark):
    """Метка вне 1…0x7FFFFFFF — не правило, а мусор в тексте операции (или
    метка, которую ядро прочтёт иначе)."""
    with pytest.raises(ValueError):
        Image().with_rules([("rt_src_u2", "vpn_u2")], mark)


@pytest.mark.parametrize("link", BAD_LINKS)
def test_with_clamp_refuses_a_link_out_of_shape(link):
    with pytest.raises(ValueError):
        Image().with_clamp(link)


def test_names_in_shape_still_pass():
    img = Image().with_dst("vpn_u2").with_src("rt_src_u2", ["10.8.1.5"]).with_rules([("rt_src_u2", "vpn_u2")], 1)
    img = img.with_clamp("awglink").with_clamp("awg-link.1")
    assert img.dst == ("vpn_u2",) and img.rules == (("rt_src_u2", "vpn_u2"),) and img.mark == 1
    assert img.clamps == ("awg-link.1", "awglink")
    assert Image().with_rules([("rt_src_u2", "vpn_u2")], 0x7FFFFFFF).mark == 0x7FFFFFFF
