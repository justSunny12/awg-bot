"""Граница шлюза в канале ВПС ↔ шлюз: вызовов и событий в канале нет, закрытые
списки равны замороженным.

Канал конфигурации — не транспорт операций: сервер ведёт шлюз документом и
закрытым набором видов сообщений, шлюз отвечает снимком и ответами. Здесь
сторожится, что это так и остаётся:

- ни один отправитель и ни один разбор частей канала (слушатель сервера, клиент
  шлюза, общие перечни канала) не знает видов вызова и события (`rpc`, `rpc_r`,
  `evt`, `evt_ack`);
- виды сообщений в обе стороны, разделы документа, ключи `env` и почты, поля
  снимка и возможности первого сообщения равны эталону провода
  (`tests/wire/kinds.json`) и замороженным перечням прежней формы.

Цена ошибки: вид вызова в канале — сервер получает управление шлюзом (SSH,
свои списки, вопросы локальной сети) через линк, мимо человека на шлюзе; новое
поле снимка или новый раздел документа — сервер узнаёт о локальной сети больше,
чем видел до сих пор, и это расширение никто не решал; сдвиг прежнего перечня —
шлюз прежнего выпуска получает слово, которого не разберёт, и молча его
игнорирует.

Списки снимаются с кода разбором AST, не руками. Сами сборщики проверены на
подложенных нарушениях — сторож, который не видит нарушения, хуже
отсутствующего.
"""
from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from awgbot.agent.gw.channel import common as gw_common
from awgbot.agent.gw.channel import dispatch as gw_dispatch
from awgbot.agent.slots.channel import common as srv_common
from awgbot.common.gwchan import gwcfg, gwsnapshot, id1
from tests.archkit import PKG, ROOT

pytestmark = pytest.mark.unit

KINDS_JSON = ROOT / "tests" / "wire" / "kinds.json"

# части канала: слушатель сервера, клиент шлюза, общие перечни обеих сторон
SERVER_PARTS = (PKG / "agent" / "slots" / "channel", PKG / "runtime" / "linkserver")
GATEWAY_PARTS = (PKG / "agent" / "gw" / "channel", PKG / "runtime" / "linkclient")
SHARED_PARTS = (PKG / "common" / "gwchan",)
# проба кворума уходит в канал из такта гостевого канала шлюза той же отправкой клиента
GUESTLINK = PKG / "runtime" / "guestlink.py"

# виды вызова операций и событий: в канале конфигурации их не бывает
FORBIDDEN_KINDS = frozenset({"rpc", "rpc_r", "evt", "evt_ack"})

SERVER_SENDERS = ("send", "_join_send")
GATEWAY_SENDERS = ("_send", "_send_result", "pack")


def _frozen() -> dict:
    return json.loads(KINDS_JSON.read_text(encoding="utf-8"))


def _files(parts: tuple[Path, ...]) -> list[Path]:
    out: list[Path] = []
    for part in parts:
        if part.is_file():
            out.append(part)
        else:
            out += sorted(p for p in part.rglob("*.py") if "__pycache__" not in p.parts)
    return out


def _str(node: ast.AST) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def sent_kinds(paths: list[Path], senders: tuple[str, ...]) -> set[str]:
    """Виды из вызовов отправки `x.send(slot, "вид", …)`: строковый литерал среди первых двух аргументов."""
    out: set[str] = set()
    for path in paths:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in senders:
                out.update(k for k in map(_str, node.args[:2]) if k)
    return out


def parsed_kinds(paths: list[Path]) -> set[str]:
    """Виды из сравнений `kind == "x"`, `kind in ("x", "y")`, `msg.get("t") == "x"`."""
    out: set[str] = set()

    def is_kind(e: ast.AST) -> bool:
        if isinstance(e, ast.Name) and e.id == "kind":
            return True
        return (isinstance(e, ast.Call) and isinstance(e.func, ast.Attribute) and e.func.attr == "get"
                and len(e.args) == 1 and _str(e.args[0]) == "t")

    for path in paths:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Compare) and is_kind(node.left):
                for right in node.comparators:
                    vals = right.elts if isinstance(right, (ast.Tuple, ast.List, ast.Set)) else [right]
                    out.update(k for k in map(_str, vals) if k)
    return out


def forbidden_literals(paths: list[Path]) -> list[str]:
    """Любой строковый литерал, равный виду вызова или события, — с местом. Шире
    отправителей и разборов: ловит и таблицу обработчиков `{"rpc": …}`, и
    сравнение с другим именем переменной."""
    found: list[str] = []
    for path in paths:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if _str(node) in FORBIDDEN_KINDS:
                found.append(f"{path.relative_to(path.parents[2]).as_posix()}:{node.lineno} {_str(node)!r}")
    return found


def link_lists(server: list[Path], gateway: list[Path], guest: list[Path]) -> dict[str, list[str]]:
    """Виды обеих сторон в той же раскладке, что в эталоне провода."""
    return {"server_sends": sorted(sent_kinds(server, SERVER_SENDERS)),
            "server_parses": sorted(parsed_kinds(server)),
            "gateway_sends": sorted(sent_kinds(gateway, GATEWAY_SENDERS) | sent_kinds(guest, ("_send",))),
            "gateway_parses": sorted(parsed_kinds(gateway))}


def _code_lists() -> dict[str, list[str]]:
    return link_lists(_files(SERVER_PARTS), _files(GATEWAY_PARTS), [GUESTLINK])


# ── в канале нет вызовов и событий ───────────────────────────────────────────

def test_the_channel_parts_exist_and_hold_code():
    """Пути частей канала живы: переезд каталога без правки здесь дал бы
    пустой обход и «чисто» даром."""
    for parts in (SERVER_PARTS, GATEWAY_PARTS, SHARED_PARTS):
        assert len(_files(parts)) >= 3, f"части канала не найдены: {parts}"
    assert GUESTLINK.is_file(), GUESTLINK


def test_no_sender_and_no_parser_of_the_channel_knows_a_call_or_an_event():
    """Ни одна сторона канала не шлёт и не разбирает вызов операции или событие."""
    lists = _code_lists()
    for name, kinds in lists.items():
        assert not FORBIDDEN_KINDS & set(kinds), f"{name}: в канале вид вызова или события {sorted(FORBIDDEN_KINDS & set(kinds))}"
    shared = sent_kinds(_files(SHARED_PARTS), SERVER_SENDERS + GATEWAY_SENDERS) | parsed_kinds(_files(SHARED_PARTS))
    assert not FORBIDDEN_KINDS & shared, sorted(FORBIDDEN_KINDS & shared)


def test_no_channel_module_carries_a_call_or_event_kind_as_a_literal():
    paths = _files(SERVER_PARTS + GATEWAY_PARTS + SHARED_PARTS) + [GUESTLINK]
    found = forbidden_literals(paths)
    assert found == [], (
        "в частях канала ВПС ↔ шлюз появился вид вызова или события — канал конфигурации не транспорт "
        f"операций, сервер ведёт шлюз только документом: {found}")


def test_the_scanners_see_a_planted_call_kind_in_every_form(tmp_path):
    """Подложенное нарушение каждого вида видно: отправка, разбор по `kind`,
    разбор по полю `t`, таблица обработчиков."""
    planted = tmp_path / "a" / "b" / "planted.py"
    planted.parent.mkdir(parents=True)
    planted.write_text(
        "def f(self, slot, kind, msg):\n"
        "    self.send(slot, 'rpc', {'op': 'gw.repair'})\n"
        "    self._send('evt', {})\n"
        "    if kind == 'rpc_r':\n"
        "        pass\n"
        "    if msg.get('t') in ('evt_ack', 'ask'):\n"
        "        pass\n"
        "HANDLERS = {'evt': None}\n", encoding="utf-8")
    assert sent_kinds([planted], SERVER_SENDERS) == {"rpc"}
    assert sent_kinds([planted], GATEWAY_SENDERS) == {"evt"}
    assert parsed_kinds([planted]) == {"rpc_r", "evt_ack", "ask"}
    assert len(forbidden_literals([planted])) == 5, forbidden_literals([planted])


# ── виды сообщений: равны эталону ────────────────────────────────────────────

def test_the_kinds_of_both_sides_equal_the_frozen_standard():
    """Новый вид в любую сторону — расширение границы шлюза: оно приходит
    вместе с эталоном провода, а не само по себе."""
    frozen = _frozen()["link"]
    got = _code_lists()
    assert got["server_sends"], "сборщик видов пуст — регресс разбора, а не граница"
    for name, kinds in got.items():
        assert kinds == frozen[name], (
            f"{name}: виды разошлись с эталоном — лишние {sorted(set(kinds) - set(frozen[name]))}, "
            f"пропали {sorted(set(frozen[name]) - set(kinds))}")


def test_the_gateway_quorum_words_equal_the_frozen_standard():
    assert list(gw_dispatch.QUORUM_WORDS) == _frozen()["link"]["gateway_quorum_words"], gw_dispatch.QUORUM_WORDS


def test_a_planted_new_kind_breaks_the_equality_with_the_standard(tmp_path):
    planted = tmp_path / "planted.py"
    planted.write_text("def f(self, slot):\n    self.send(slot, 'hw_report', {})\n", encoding="utf-8")
    got = link_lists(_files(SERVER_PARTS) + [planted], _files(GATEWAY_PARTS), [GUESTLINK])
    assert got["server_sends"] != _frozen()["link"]["server_sends"], "подложенный вид не замечен"
    assert "hw_report" in got["server_sends"]


# ── разделы документа и ключи ────────────────────────────────────────────────

def test_the_document_sections_are_the_frozen_prior_list():
    frozen = _frozen()["cfg"]
    assert tuple(gwcfg.SECTIONS) == id1.SECTIONS_PRIOR, (gwcfg.SECTIONS, id1.SECTIONS_PRIOR)
    assert list(id1.SECTIONS_PRIOR) == frozen["sections"], (id1.SECTIONS_PRIOR, frozen["sections"])


def test_the_new_form_differs_from_the_prior_by_exactly_admin_and_bot_in_place_of_token():
    """Новая форма не прибавляет ничего, кроме описателя администратора и
    раздела бота взамен токена — на том же месте и в том же порядке остальных."""
    prior = list(id1.SECTIONS_PRIOR)
    at = prior.index("token")
    assert list(id1.SECTIONS) == prior[:at] + ["admin", "bot"] + prior[at + 1:], id1.SECTIONS


def test_the_env_and_mail_keys_going_down_are_the_frozen_lists():
    """`env` и почта — то, что сервер молча кладёт шлюзу: новый ключ — новое
    знание сервера о локальной сети или новая власть над ней."""
    frozen = _frozen()["cfg"]
    assert list(gwcfg.ENV_KEYS) == frozen["env_keys"], gwcfg.ENV_KEYS
    assert list(gwcfg.MAIL_KEYS) == frozen["mail_keys"], gwcfg.MAIL_KEYS
    assert (gwcfg.CAP, gwcfg.LINK_CONTRACT) == (frozen["cap"], frozen["link_contract"])


# ── поля снимка ──────────────────────────────────────────────────────────────

def test_the_snapshot_fields_are_the_frozen_lists():
    frozen = _frozen()["snapshot"]
    assert list(gwsnapshot.FIELDS) == frozen["fields"], (
        f"поля снимка разошлись с эталоном: лишние {sorted(set(gwsnapshot.FIELDS) - set(frozen['fields']))}, "
        f"пропали {sorted(set(frozen['fields']) - set(gwsnapshot.FIELDS))}")
    assert list(gwsnapshot.FACT_FIELDS) == frozen["fact_fields"], gwsnapshot.FACT_FIELDS
    assert list(gwsnapshot.BUNDLE_FIELDS) == frozen["bundle_fields"], gwsnapshot.BUNDLE_FIELDS


def test_the_section_prints_in_the_snapshot_cover_exactly_the_prior_sections():
    """Снимок несёт отпечаток каждого раздела документа и ничего сверх: отпечаток
    раздела, которого сервер не шлёт, — сведение о шлюзе мимо документа."""
    cfg = gwsnapshot._CFG_SECTIONS
    assert len(set(cfg)) == len(cfg), f"повтор в разделах снимка: {cfg}"
    assert set(cfg) == set(_frozen()["cfg"]["sections"]), sorted(set(cfg) ^ set(_frozen()["cfg"]["sections"]))


# ── возможности первого сообщения ────────────────────────────────────────────

def test_the_prior_capabilities_are_the_frozen_standard():
    frozen = _frozen()["caps"]
    assert list(id1.CAPS_PRIOR) == frozen["gateway_hello"], id1.CAPS_PRIOR
    assert list(id1.SERVER_CAPS_PRIOR) == frozen["server_role"], id1.SERVER_CAPS_PRIOR


@pytest.mark.parametrize("declared, prior", [
    (lambda: gw_common.CAPS, id1.CAPS_PRIOR),
    (lambda: srv_common.SERVER_CAPS, id1.SERVER_CAPS_PRIOR),
], ids=["gateway_hello", "server_role"])
def test_the_declared_capabilities_are_the_prior_list_with_at_most_the_new_one_at_the_end(declared, prior):
    """Что сторона объявляет — прежний перечень, к которому дописана разве что
    возможность новой формы: любая другая — новая договорённость мимо эталона."""
    got = tuple(declared())
    assert got in (prior, prior + (id1.CAP,)), f"объявлено {got}, допустимо {prior} или с {id1.CAP!r} в конце"


def test_a_gateway_of_the_prior_release_is_told_exactly_the_frozen_server_capabilities():
    assert list(id1.server_caps(id1.CAPS_PRIOR)) == _frozen()["caps"]["server_role"]
    assert list(id1.server_caps(())) == _frozen()["caps"]["server_role"]


def test_a_planted_capability_or_field_is_seen(monkeypatch):
    """Подложенное расширение каждого перечня заметно сторожам выше."""
    monkeypatch.setattr(gw_common, "CAPS", id1.CAPS_PRIOR + ("ssh1",))
    with pytest.raises(AssertionError):
        test_the_declared_capabilities_are_the_prior_list_with_at_most_the_new_one_at_the_end(
            lambda: gw_common.CAPS, id1.CAPS_PRIOR)
    monkeypatch.setattr(gwsnapshot, "FIELDS", gwsnapshot.FIELDS + ("cpu_temp",))
    with pytest.raises(AssertionError):
        test_the_snapshot_fields_are_the_frozen_lists()
    monkeypatch.setattr(gwsnapshot, "_CFG_SECTIONS", gwsnapshot._CFG_SECTIONS + ("ssh",))
    with pytest.raises(AssertionError):
        test_the_section_prints_in_the_snapshot_cover_exactly_the_prior_sections()
    monkeypatch.setattr(gwcfg, "ENV_KEYS", gwcfg.ENV_KEYS + ("SSH_PORT",))
    with pytest.raises(AssertionError):
        test_the_env_and_mail_keys_going_down_are_the_frozen_lists()
