"""Уведомление «конфиг принят в параметры службы хоста»: имена выброшенных ключей и путь прежнего файла — моноширинным
и экранированными; ноль комментариев не выводится; строки о своих командах и о `PostDown` — только когда они есть.

Цена ошибки: администратору говорят про `PostDown`, которого у него не было, или молчат про тот, что был (его
правила висят до перезагрузки); путь с `<` ломает разметку и сообщение не доходит.
"""
from __future__ import annotations

from datetime import timedelta, timezone

from awgbot.proto import events as ev
from awgbot.render import events

TZ = timezone(timedelta(hours=3))
PATH = "/var/lib/awg-core/iface-prev/awg0.conf"


def _shown(keys: list[str], comments: int, path: str = PATH, peer_keys: list[str] | None = None,
           peers: int = 0) -> str:
    tmpl = events.find(ev.evt_interface_config_edited, "left", "admin")
    assert tmpl is not None
    return tmpl.marked({"iface": "awg0", "keys": keys, "comments": comments, "path": path,
                        "peer_keys": peer_keys or [], "peers": peers}, TZ)


def test_names_and_path_are_monospace_and_the_last_line_has_no_period():
    got = _shown(["PostUp", "PostDown", "DNS"], 2)
    for name in ("PostUp", "PostDown", "DNS"):
        assert f"<code>{name}</code>" in got
    assert f"<code>{PATH}</code>" in got and "2" in got.splitlines()[0]
    lines = got.splitlines()
    assert len(lines) == 4, "нет строки о своих командах или о PostDown"
    assert not lines[0].endswith(".") and not lines[-1].endswith(".")
    assert all(line.endswith(".") for line in lines[1:-1]), "середина многострочного без точки"


def test_lines_about_commands_and_postdown_only_when_they_are_there():
    assert len(_shown(["DNS", "Table"], 0).splitlines()) == 2
    assert len(_shown(["PostUp"], 0).splitlines()) == 3
    assert len(_shown(["postdown"], 0).splitlines()) == 4, "awg-quick читает ключи без учёта регистра"


def test_zero_comments_and_no_keys_are_not_shown():
    only_keys = _shown(["DNS"], 0)
    assert " 0 " not in only_keys and "<code>DNS</code>" in only_keys
    only_comments = _shown([], 3)
    assert "<code>" in only_comments and only_comments.count("<code>") == 2, "пустой перечень ключей выведен"


def test_peer_keys_and_peers_off_the_rule_are_named_on_the_first_line():
    got = _shown([], 0, peer_keys=["Endpoint", "PersistentKeepalive"], peers=3)
    first = got.splitlines()[0]
    assert "<code>Endpoint</code>" in first and "<code>PersistentKeepalive</code>" in first and "3" in first
    assert len(got.splitlines()) == 2, "без хуков — строки о своих командах быть не должно"
    assert " 0 " not in _shown(["DNS"], 0, peer_keys=["Endpoint"]), "ноль пиров не по правилу выведен"


def test_the_variant_has_its_own_thread_and_no_expiry():
    """Правка руками (`noted`, `restored`) идёт в нить `interface_config` и не вытесняет сообщение о приёме."""
    from awgbot.proto import events_load
    rec = events_load.catalog()[ev.evt_interface_config_edited]
    left, noted = rec.resolved("left"), rec.resolved("noted")
    assert left.thread is not None and noted.thread is not None
    data = {"iface": "awg0"}
    assert left.thread.key(data, "left") != noted.thread.key(data, "noted"), "приём делит нить с правкой руками"
    assert noted.thread.key(data, "noted") == rec.resolved("restored").thread.key(data, "restored")
    assert left.ttl.kind == "none", "сообщение о приёме гаснет по сроку"


def test_markup_in_the_path_is_escaped():
    got = _shown(["Foo_1"], 1, "/x/&<y>.conf")
    assert "<code>Foo_1</code>" in got and "/x/&amp;&lt;y&gt;.conf" in got
