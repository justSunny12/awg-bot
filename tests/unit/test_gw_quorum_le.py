"""Голосующий шлюза сообщает резерву эпоху, которую сервер AWG назвал в последнем
ответе на пробу кворума: поле `le` слова `qview` гостевого канала
(domain/gateway/reserve/quorum.py, правило голосующего — common/quorum/voter.py).

`le` — эпоха журнала сервера из его ответа, а не известная шлюзу (поднятая по
`qtake` шлюз несёт в пробах, но сервер под ней мог и не отвечать). Ответа ещё не
было — поля нет. `qview` резерву уходит при смене взгляда и при смене `le`;
прежние `le` и взгляд — тишина, как прежде. Своему серверу (канал
конфигурации) взгляд уходит без поля: оно из словаря гостевого канала.

Хост — подмены infra/quoprobe, файлы quorum.json и reserve.json — во временном
каталоге, ответы — настоящие датаграммы `Reply`, часы — модельные.

Цена ошибки: `le` из своей эпохи шлюза — резерв считал бы, что сервер ответил под
эпохой гостя, которой у него нет; `le` без слова при смене — факт до резерва не
доходит, пока не сменится взгляд; слово при каждом ответе — шум в гостевом канале
раз в период пробы; новое `le` при «не вижу» — повтор «нет» и новое обязательство.
"""
from __future__ import annotations

import json
import types

import pytest

from awgbot.domain.gateway import GatewayServices
from awgbot.domain.gateway.reserve import quorum as qmod
from awgbot.domain.gateway.reserve.quorum_disk import EPOCH_STEP_MAX
from awgbot.infra import quoprobe
from awgbot.infra.db import Database
from awgbot.util.quorum.probe import Info, Probe, Reply

pytestmark = pytest.mark.unit

H = "[Interface]\nAddress = 169.254.88.5/32\nPrivateKey = DUMMY\n\n[Peer]\nAllowedIPs = 169.254.88.1/32\nEndpoint = 203.0.113.10:43125\n"
R = H.replace("169.254.88.1/32", "169.254.88.2/32").replace("203.0.113.10", "198.51.100.7")


class _Clock:
    def __init__(self) -> None:
        self.t = 5000.0

    def monotonic(self) -> float:
        return self.t


@pytest.fixture()
def clock(monkeypatch):
    c = _Clock()
    monkeypatch.setattr(qmod, "time", types.SimpleNamespace(monotonic=c.monotonic))
    return c


@pytest.fixture()
def gw(tmp_path, clock, monkeypatch):
    standing: dict[str, str] = {}

    def up(name, conf, port=0):
        same = standing.get(name) == conf
        standing[name] = conf
        return "up: same" if same else "up: ok"
    monkeypatch.setattr(quoprobe, "standing", lambda: sorted(standing))
    monkeypatch.setattr(quoprobe, "up", up)
    monkeypatch.setattr(quoprobe, "raised", lambda name, conf, port=0: up(name, conf, port) != quoprobe.UP_SAME)
    monkeypatch.setattr(quoprobe, "down", lambda name: standing.pop(name, None) and "down: ok")
    monkeypatch.setattr(quoprobe, "wipe", lambda: standing.clear() or "wipe: ok")
    d = Database(tmp_path / "gw.db")
    d.init_schema()
    svc = GatewayServices(d)
    svc._RSV_STORE = tmp_path / "reserve.json"
    svc._QUO_STORE = tmp_path / "quorum.json"
    svc.set_reserve = lambda **kw: (tmp_path / "reserve.json").write_text(
        json.dumps({"slot": 1, "name": "Alpha", "state": "idle", **kw}), encoding="utf-8")
    svc.set_reserve()
    svc.quorum_apply({"l": "a", "g": 4, "members": ["a", "b", "a1", "a2"], "t": 2, "port": 8789, "e": 12,
                      "probes": {"h": H, "r": R}, "point": {}})
    return svc


def _next_probe(gw, clock, name: str = "awgqah") -> Probe:
    """Такт за тактом (по 1 с), пока правило не скажет «пора пробу» к зонду `name`."""
    for _ in range(60):
        probes = [a for a in gw.quorum_tick(clock.t) if a[0] == "probe" and a[1] == name]
        if probes:
            return Probe.parse(probes[0][2])
        clock.t += 1
    raise AssertionError(f"за 60 с проба к {name} не ушла")


def _reply(gw, clock, *, e: int, name: str = "awgqah") -> list[tuple]:
    p = _next_probe(gw, clock, name)
    data = Reply(p.l, p.g, e, "lead", p.s, 2, 3, Info(hs=7, flow=True, at="2026-11-02T14:07:10")).encode()
    acts = gw.quorum_reply_in(name, data)
    clock.t += 1
    return acts


def _guest(acts) -> list[dict]:
    return [a[2] for a in acts if a[:2] == ("guest", "qview")]


def _sees(gw, clock, *, e: int = 12) -> list[tuple]:
    """Два ответа подряд — «вижу»; действия второго."""
    assert _reply(gw, clock, e=e) == [], "условие теста: «вижу» по одному ответу"
    return _reply(gw, clock, e=e)


def _voter(gw, name: str = "awgqah"):
    return gw._gw_qvoters[name]


# ── поле и его источник ─────────────────────────────────────────────────────

def test_the_view_to_the_reserve_carries_the_epoch_of_the_last_reply(gw, clock):
    acts = _sees(gw, clock)
    (body,) = _guest(acts)
    assert (body["w"], body["e"], body["le"]) == ("see", 12, 12), body
    link = [a[2] for a in acts if a[:2] == ("link", "qview")]
    assert link and "le" not in link[0], "эпоха ответа ушла своему серверу — поле только гостевого канала"


def test_without_a_reply_there_is_no_le(gw, clock):
    seen: list[tuple] = []
    for _ in range(30):
        seen += gw.quorum_tick(clock.t)
        clock.t += 5
    (body,) = _guest(seen)
    assert body["w"] == "uns" and "le" not in body, f"«не знаю» эпохи ответа отдано числом: {body}"


def test_le_is_the_servers_epoch_not_the_one_the_gateway_raised_by_qtake(gw, clock):
    """После `qtake` шлюз несёт в пробах e + 1, а сервер ещё отвечает под своей e: `le` —
    его e, и слова нет (ни взгляд, ни `le` не сменились)."""
    _sees(gw, clock)
    gw.reserve_guest_in("qtake", {"l": "a", "e": 12})
    assert _voter(gw).epoch == 13, "условие теста: эпоха шлюза поднята по qtake"
    acts = _reply(gw, clock, e=12)
    assert _guest(acts) == [], f"сервер ответил под той же эпохой — слово резерву: {acts}"
    assert _voter(gw).le == 12


# ── когда уходит ────────────────────────────────────────────────────────────

def test_a_new_epoch_in_the_reply_goes_to_the_reserve_once_with_the_same_view(gw, clock):
    """Сервер принял эпоху, поднятую по `qtake` (ответил под ней): `qview{see, le}` резерву
    одним словом — только гостевым каналом; следующий ответ под той же эпохой — тишина."""
    _sees(gw, clock)
    gw.reserve_guest_in("qtake", {"l": "a", "e": 12})
    _reply(gw, clock, e=12)
    acts = _reply(gw, clock, e=13)
    assert [a[:2] for a in acts] == [("guest", "qview")], f"смена эпохи ответа — не одно слово резерву: {acts}"
    body = acts[0][2]
    assert (body["w"], body["le"], body["e"]) == ("see", 13, 13) and body["i"]["hs"] == 7, body
    assert gw.quorum_section()["views"]["awgqah"]["w"] == "see"
    assert _reply(gw, clock, e=13) == [], "прежние эпоха ответа и взгляд — снова слово"


def test_a_greater_epoch_adopted_from_the_reply_is_told_to_the_reserve(gw, clock):
    _sees(gw, clock)
    acts = _reply(gw, clock, e=14)
    assert [b["le"] for b in _guest(acts)] == [14], acts


def test_the_same_le_and_view_say_nothing_for_many_replies(gw, clock):
    _sees(gw, clock)
    acts: list[tuple] = []
    for _ in range(10):
        acts += _reply(gw, clock, e=12)
    assert [a for a in acts if a[0] in ("guest", "link")] == [], "qview без смены взгляда и эпохи ответа"


def test_a_new_le_while_the_view_is_uns_waits_for_see(gw, clock):
    """«Не вижу», и пришёл один ответ под новой эпохой: взгляд ещё «не вижу» — слова нет (повтор
    «нет» — новое обязательство); второй ответ — «вижу», и `le` едет с ним."""
    seen: list[tuple] = []
    for _ in range(30):
        seen += gw.quorum_tick(clock.t)
        clock.t += 5
    assert [b["w"] for b in _guest(seen)] == ["uns"], "условие теста: «не вижу»"
    pledge = dict(_voter(gw).pledge or {})
    assert _reply(gw, clock, e=13) == [], "первый ответ после «не вижу» ушёл резерву"
    assert dict(_voter(gw).pledge or {}) == pledge, "обязательство «нет» обновлено без слова"
    (body,) = _guest(_reply(gw, clock, e=13))
    assert (body["w"], body["le"]) == ("see", 13), body


def test_an_epoch_far_ahead_is_not_told_as_le(gw, clock):
    """Эпоха ответа далеко впереди известной не принимается (ответ — жизнь сервера, эпоха — нет):
    `le` остаётся последней принятой, а не подставленной эпохой самого шлюза."""
    _sees(gw, clock)
    gw.reserve_guest_in("qtake", {"l": "a", "e": 12})
    acts = _reply(gw, clock, e=12 + EPOCH_STEP_MAX + 50)
    assert _guest(acts) == [] and _voter(gw).le == 12, (acts, _voter(gw).le)


def test_a_new_guest_session_gets_the_view_with_le_first(gw, clock):
    _sees(gw, clock, e=12)
    gw._quo_reserve_online, gw._quo_guest_session = True, 7
    (body,) = _guest(gw.quorum_tick(clock.t))
    assert (body["w"], body["le"]) == ("see", 12), body


def test_the_answer_to_qask_carries_le(gw, clock):
    _sees(gw, clock)
    (body,) = _guest(gw.reserve_guest_in("qask", {"l": "a", "g": 4}))
    assert body["le"] == 12, body


def test_a_reply_of_the_clone_never_goes_to_the_reserve(gw, clock):
    """Зонд к клону основы у резерва: его ответы — эпоха гостя; взгляд о клоне — только
    своему серверу, и смена эпохи ответа клона гостевым каналом не уходит."""
    gw.set_reserve(state="away")
    clock.t += 1
    for e in (12, 12, 13, 14):
        acts = _reply(gw, clock, e=e, name="awgqar")
        assert _guest(acts) == [], f"ответ клона ушёл резерву: {acts}"
    assert all("le" not in a[2] for a in acts if a[:2] == ("link", "qview"))
