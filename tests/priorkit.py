"""
priorkit.py — «что прочтёт прежний выпуск»: слово канала пары, собранное
нынешним деревом, разбирает код тега v4.2.0 в отдельном интерпретаторе.

Второй сервер пары обновляется позже первого и какое-то время остаётся на
4.2.0. Ему уходят слова, которые строит нынешний код; принять или отвергнуть
их решает его словарь видов (`awgbot/util/pairproto.py` тега), а готовность
направлений — его матрица (`awgbot/domain/services/reserve/compat.py` тега).
Здесь оба вызываются настоящим кодом тега — не пересказом.

Как пользоваться (в тесте):

    from tests import priorkit

    @pytest.fixture(scope="module")
    def prior(tmp_path_factory):
        return priorkit.prior_or_skip(tmp_path_factory)

    seen = prior.st(body)              # тело `st` от второй стороны
    seen = prior.word("hello", body, sender=priorkit.ACCEPTOR)
    seen = prior.guest_word("qview", body)                    # слово гостевого канала от шлюза
    many = prior.read([priorkit.req("st", b1), priorkit.req("st", b2)])   # одним запуском
    after = prior.pkg_after(gen=3, fp=fp, reply={"t": "pkg_ok", "gen": 3, "fp": fp}, st_pkg={"gen": 3, "fp": fp})
    seen = prior.probes_in(l="b", g=3, members=["b", "a", "b1"], epoch=7, probes=[(data, src)])

Ответ — словарь:
- `accepted` — разбор словаря тега прошёл; `unknown_kind` — вид тегу незнаком
  (он его пропускает, сессия цела); иначе `rejected` — по какому полю и почему:
  `{"field", "why": missing | type | cap | side}` (сессия рвётся — так тег
  обходится с неверным телом известного вида);
- `kept` / `ignored` — поля, которые тег из тела взял, и которые молча отбросил;
- для `st`: `peer` — сторона второго сервера так, как её строит обработчик `st`
  тега, `out` / `in` — направления «пользователи тега → к нам» и «наши → к
  тегу»: `{"ready", "by", "why"}`, где `by` — какая функция причины тега
  сработала (`peer_off` — у второй стороны выключена готовность, `mine_off` —
  у самого тега, `older` — выпуск приёмника младше источника (правило «новый
  принимает старого»), `other` — прочие правила матрицы, пусто — готово); `why` —
  строка тега как есть, только для сообщения при падении; `pkg_common` —
  старший общий формат пакета по `pkg_format` тега; `journal` — поведёт ли
  тег журнал с этой стороной (`journal_pair` тега); `hosting_missing` —
  каких возможностей приёма пользователей тег у второй стороны не видит;
  `out_if_ready` / `in_if_ready` — те же направления, будь готовность второй
  стороны включена (следующий рубеж матрицы);
- для `hello` с полями сопряжения и `pair_eph`: `peer` — сторона по полям
  слова, `pair_gate` — пустит ли тег сопряжение по выпуску и кворуму
  (`ok` | `old`; для `pair_eph` тег рубежа не держит — всегда `ok`);
- для `pair_refused`: `refusal` — что принявший тега скажет своему
  администратору: `known` — причину он знает (строка не общая «отказал»),
  `text` — строка тега как есть, только для сообщения при падении.

Своя сторона тега («мой сервер на 4.2.0») — `MINE`, правится полем `mine` в
запросе. Сеть закрыта, ключей и хоста код не касается.

Запуск сценарием — только изнутри (`PriorPair`): `python priorkit.py --tree
<корень дерева тега>`, запросы JSON-списком на stdin. Файл в этом режиме не
импортирует ничего из tests/ — дерево тега их путей не знает.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TAG = "v4.2.0"
INVITER, ACCEPTOR = "inviter", "acceptor"
GATEWAY = "gateway"               # гостевой канал: шлюз основы → резерв
PKG_FLOW = "@pkg_flow"            # не вид слова: запрос «что тег сделает со своим пакетом» (PriorPair.pkg_after)
PROBE_FLOW = "@probe_flow"        # не вид слова: запрос «примет ли и посчитает ли ответчик тега пробы» (PriorPair.probes_in)

# Сервер на 4.2.0 глазами своего кода: всё включено, шлюз есть, журнал есть.
MINE = {"name": "Prior", "version": "4.2.0", "gen": 0, "ports": [47999], "ready": True, "gw": True, "journal": True}


def clean_env() -> dict:
    """Окружение отдельного интерпретатора: без путей и секретов хоста — их
    сценарий задаёт сам."""
    return {k: v for k, v in os.environ.items() if not k.startswith("AWG_BOT_") and k != "PYTHONPATH"}


def have_tag() -> bool:
    r = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "-q", "--verify", f"{TAG}^{{commit}}"],
                       capture_output=True, text=True)
    return r.returncode == 0


def unpack_tag(base: Path) -> Path:
    """Код тега, шаблоны conf и install — в `base/tree` (git archive)."""
    tree = base / "tree"
    tree.mkdir()
    tar = subprocess.run(["git", "-C", str(ROOT), "archive", TAG, "awgbot", "conf", "install"],
                         capture_output=True, check=True).stdout
    subprocess.run(["tar", "-x", "-C", str(tree)], input=tar, check=True)
    return tree


def req(kind: str, body: dict, *, sender: str = ACCEPTOR, mine: dict | None = None, guest: bool = False) -> dict:
    """Запрос к тегу: вид, тело (без конверта), сторона отправителя, правки своей стороны тега;
    `guest` — слово гостевого канала (словарь `GUEST_KINDS` тега, стороны `gateway` / `reserve`)."""
    return {"kind": kind, "body": body, "sender": sender, "mine": dict(mine or {}), "guest": bool(guest)}


class PriorPair:
    """Код тега на распакованном дереве: каждый `read` — один отдельный интерпретатор."""

    def __init__(self, tree: Path, cwd: Path):
        self.tree, self.cwd = tree, cwd

    def read(self, requests: list[dict]) -> list[dict]:
        proc = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--tree", str(self.tree)],
                              input=json.dumps(requests), capture_output=True, text=True, env=clean_env(),
                              cwd=str(self.cwd), timeout=120)
        if proc.returncode != 0:
            raise AssertionError(f"код тега {TAG} не отработал (rc={proc.returncode}):\n{proc.stderr[-3000:]}")
        return json.loads(proc.stdout)

    def word(self, kind: str, body: dict, *, sender: str = ACCEPTOR, mine: dict | None = None) -> dict:
        return self.read([req(kind, body, sender=sender, mine=mine)])[0]

    def guest_word(self, kind: str, body: dict, *, sender: str = GATEWAY) -> dict:
        """Слово гостевого канала: разбор словарём тега (`accepted`, `kept`, `ignored`, `rejected`)."""
        return self.read([req(kind, body, sender=sender, guest=True)])[0]

    def st(self, body: dict, *, sender: str = ACCEPTOR, mine: dict | None = None) -> dict:
        return self.word("st", body, sender=sender, mine=mine)

    def pkg_after(self, *, gen: int, fp: str, reply: dict, st_pkg: dict) -> dict:
        """Пакет тега `gen`/`fp` ушёл и ждёт ответа: ответ `reply` (`{"t": "pkg_ok", "gen", "fp"}`
        или `{"t": "pkg_bad", "gen", "reason"}`), затем `st` второй стороны с полем `pkg` = `st_pkg`
        — что сделает с пакетом код тега (`reserve_pkg_ok` / `reserve_pkg_bad`, затем
        `reserve_pkg_resend_if_stale`). Ответ: `confirmed` — подтверждённые поколение и
        отпечаток, `pending` — пакет всё ещё ждёт ответа, `marked` — отметка «собрать пакет
        снова», `retry` — повтор отвергнутого после отступа."""
        return self.read([req(PKG_FLOW, {"gen": int(gen), "fp": str(fp), "reply": dict(reply),
                                         "st_pkg": dict(st_pkg)})])[0]

    def probes_in(self, *, l: str, g: int, members: list[str], epoch: int, probes: list[tuple[bytes, str]]) -> dict:
        """Ответчик линии `l` тега (лидер дома, состав `members` поколения `g`, эпоха `epoch`) получает
        датаграммы проб `probes` — (байты, адрес источника) по порядку — настоящим методом примеси
        лидера тега (domain/services/reserve/quorum/leader.py: reserve_quorum_probe_in). Ответ:
        `replies` — ответ на каждую пробу (hex; None — проба не принята), `yes` — узлы, чьё «да»
        тег считает после всех проб, `v` — число голосующих, `adopted` — эпохи, которые тег принял бы
        по пробам (чужая эпоха больше своей)."""
        return self.read([req(PROBE_FLOW, {"l": l, "g": int(g), "members": list(members), "epoch": int(epoch),
                                           "probes": [{"hex": bytes(b).hex(), "src": str(s)} for b, s in probes]})])[0]


def prior_or_skip(tmp_path_factory) -> PriorPair:
    """Для фикстуры модуля: тег распакован один раз; без тега в репозитории — пропуск."""
    import pytest
    if not have_tag():
        pytest.skip(f"нет тега {TAG} в репозитории")
    base = tmp_path_factory.mktemp("prior-tag")
    return PriorPair(unpack_tag(base), base)


# ── сценарий в интерпретаторе тега ───────────────────────────────────────────

def _prepare(tree: Path) -> None:
    import tempfile
    import shutil
    import atexit
    os.environ["AWG_BOT_CONF_DIR"] = str(tree / "conf")   # шаблоны дерева, не /etc/awg-bot хоста
    data = tempfile.mkdtemp(prefix="awg-prior-data-")
    atexit.register(shutil.rmtree, data, True)
    os.environ["AWG_BOT_DATA_DIR"] = data
    os.environ["AWG_BOT_ENV"] = os.devnull
    os.environ["BOT_TOKEN"] = "12345:test-token"
    os.environ["ADMIN_ID"] = "1"
    os.environ.pop("AWG_BOT_GUEST", None)
    here = str(Path(__file__).resolve().parent)
    sys.path[:] = [p for p in sys.path if p and os.path.abspath(p) != here]
    sys.path.insert(0, str(tree))
    import socket

    def _no_net(*_a, **_k):
        raise OSError("код тега: сеть закрыта")
    socket.socket.connect = _no_net                   # type: ignore[method-assign]
    socket.getaddrinfo = _no_net                      # type: ignore[assignment]
    socket.create_connection = _no_net                # type: ignore[assignment]


def _rejected(pp, kind: str, body: dict, sender: str, err: Exception, proto: str = "") -> dict:
    """Причина отказа словаря тега — по его же словарю: поле и вид нарушения."""
    proto = proto or pp.PAIR_PROTO
    who, fields = pp.kinds_for(proto)[kind]
    if who not in pp._SIDES[proto].get(sender, ()):
        return {"field": "", "why": "side"}
    for name, (typ, cap) in fields.items():
        if name not in body:
            if name in pp.OPTIONAL.get(kind, ()):
                continue
            return {"field": name, "why": "missing"}
        val = body[name]
        if typ is int and isinstance(val, bool) or not isinstance(val, typ):
            return {"field": name, "why": "type"}
        if cap is not None and isinstance(val, (str, list)) and len(val) > cap:
            return {"field": name, "why": "cap"}
    return {"field": "", "why": f"unclassified: {err}"}


def _mine(compat, over: dict) -> dict:
    m = {**MINE, **over}
    caps = list(compat.CAPS) + (list(compat.JOURNAL_CAPS) if m["journal"] else [])
    return {**compat.side(name=m["name"], version=m["version"], caps=caps, gen=m["gen"], ports=m["ports"],
                          ready=m["ready"], has_gateway=m["gw"]), "me": True}


def _peer_from_st(compat, body: dict) -> dict:
    # сторона второго сервера — теми же выражениями, что обработчик `st` тега
    # (domain/services/reserve/session.py: reserve_st_in): прежнего `gw` нет — ложь
    return compat.side(name=str(body.get("name") or ""), version=str(body.get("version") or ""),
                       caps=list(body.get("caps") or []), gen=int(body.get("gen") or 0),
                       ports=[int(p) for p in body.get("ports") or [] if isinstance(p, int)],
                       ready=bool(body.get("ready")), has_gateway=bool(body.get("gw")),
                       zone=str(body.get("zone") or ""))


def _direction(compat, src: dict, dst: dict, mine: dict, peer: dict) -> dict:
    ok, why = compat.direction_ready(src, dst)
    if ok:
        by = ""
    elif why == compat._not_ready(peer):
        by = "peer_off"
    elif why == compat._not_ready(mine):
        by = "mine_off"
    elif compat.direction_ready(src, {**dst, "version": src.get("version", "")}) != (ok, why):
        by = "older"                                      # причина уходит, стоит выпуску приёмника сравняться
    else:
        by = "other"
    return {"ready": bool(ok), "by": by, "why": why}


def _pkg_flow(body: dict) -> dict:
    """Пакет тега и ответ на него — настоящими методами примеси пакета тега над памятью
    вместо базы (domain/services/reserve/package.py тега: reserve_pkg_ok, reserve_pkg_bad,
    reserve_pkg_resend_if_stale)."""
    import importlib
    pkgmod = importlib.import_module("awgbot.domain.services.reserve.package")

    class _Prior(pkgmod.ReservePackageMixin):
        def __init__(self):
            self.st: dict = {}

        def rsv_get(self, key):
            return dict(self.st.get(key) or {})

        def rsv_put(self, key, data):
            self.st[key] = dict(data or {})

        def rsv_update(self, key, **fields):
            cur = self.rsv_get(key)
            cur.update(fields)
            self.st[key] = cur
            return cur

        def reserve_away(self):
            return False

        def reserve_peer_state(self):
            return self.rsv_get("rsv_peer_state")

        def reserve_peer_name(self):
            return "Now"

        def reserve_jrn_snap_dropped(self):
            pass

        def reserve_jrn_snap_ok(self, jrn):
            pass

    p = _Prior()
    gen, fp = int(body["gen"]), str(body["fp"])
    p.st["rsv_pkg_sent"] = {"gen": gen - 1, "fp": "DUMMY-prev", "pending_gen": gen, "pending_fp": fp,
                            "pending_logical": "DUMMY"}
    p.__dict__["_rsv_pkg_sending"] = {"gen": gen, "at": 0.0}
    reply = body["reply"]
    if reply["t"] == "pkg_ok":
        p.reserve_pkg_ok(int(reply["gen"]), str(reply["fp"]))
    else:
        p.reserve_pkg_bad(int(reply["gen"]), str(reply["reason"]))
    p.st["rsv_peer_state"] = {"pkg": dict(body["st_pkg"])}
    p.reserve_pkg_resend_if_stale()
    sent = p.rsv_get("rsv_pkg_sent")
    return {"confirmed": [int(sent.get("gen") or 0), str(sent.get("fp") or "")],
            "pending": int(sent.get("pending_gen") or 0) == gen and int(sent.get("gen") or 0) != gen,
            "marked": p.__dict__.get("_rsv_pkg_due_at") is not None,
            "retry": p.__dict__.get("_rsv_pkg_retry_at") is not None}


def _probe_flow(body: dict) -> dict:
    """Ответчик лидера тега над подставным составом и эпохой (без базы и сети): пробы — его же
    методом приёма, счёт «да» — его машиной лидера."""
    import importlib
    import time
    leadmod = importlib.import_module("awgbot.domain.services.reserve.quorum.leader")
    qm = importlib.import_module("awgbot.util.quorum.members")
    Timing = importlib.import_module("awgbot.util.quorum.timing").Timing
    Info = importlib.import_module("awgbot.util.quorum.probe").Info

    class _Prior(leadmod.ReserveQuorumLeaderMixin):
        def __init__(self):
            self.m = qm.Members.make(body["l"], int(body["g"]), list(body["members"]))
            self.adopted: list[int] = []

        def reserve_quorum_mine(self):
            return self.m

        def reserve_quorum_active(self):
            return True

        def reserve_quorum_active_cached(self):
            return True

        def reserve_quorum_leader_host(self):
            return self.m.l

        def reserve_quorum_epoch(self):
            return int(body["epoch"])

        def reserve_quorum_timing(self):
            return Timing()

        def _quorum_info(self):
            return Info()

        def reserve_quorum_adopt(self, e, who):
            self.adopted.append(int(e))

    p = _Prior()
    replies = []
    for one in body["probes"]:
        got = p.reserve_quorum_probe_in(bytes.fromhex(one["hex"]), str(one["src"]))
        replies.append(None if got is None else bytes(got).hex())
    ld = p._qleader
    return {"replies": replies, "yes": sorted(ld.yes_nodes(time.monotonic())) if ld is not None else [],
            "v": int(ld.v) if ld is not None else 0, "adopted": p.adopted}


def _one(pp, compat, r: dict) -> dict:
    kind, body, sender = r["kind"], r["body"], r["sender"]
    if kind == PKG_FLOW:
        return _pkg_flow(body)
    if kind == PROBE_FLOW:
        return _probe_flow(body)
    out: dict = {"accepted": False, "unknown_kind": False, "rejected": None}
    proto = pp.GUEST_PROTO if r.get("guest") else pp.PAIR_PROTO
    try:
        kept = pp.check(proto, kind, body, sender)
    except pp.UnknownKind:
        out["unknown_kind"] = True
        return out
    except pp.ProtocolError as e:
        out["rejected"] = _rejected(pp, kind, body, sender, e, proto)
        return out
    out.update(accepted=True, kept=sorted(kept), ignored=sorted(set(body) - set(kept)))
    if proto == pp.GUEST_PROTO:
        return out                                        # гостевой канал: только разбор словарём
    mine = _mine(compat, r.get("mine") or {})
    if kind == "st":
        peer = _peer_from_st(compat, kept)
        out["peer"] = peer
        out["out"] = _direction(compat, mine, peer, mine, peer)
        out["in"] = _direction(compat, peer, mine, mine, peer)
        lit = {**peer, "ready": True}
        out["out_if_ready"] = _direction(compat, mine, lit, mine, lit)
        out["in_if_ready"] = _direction(compat, lit, mine, mine, lit)
        out["pkg_common"] = compat.pkg_format(mine["caps"], peer["caps"])
        out["journal"] = bool(compat.journal_pair(mine["caps"], peer["caps"]))   # тег: reserve_jrn_on
        out["hosting_missing"] = [c for c in compat._NEEDED_TO_HOST if c not in peer["caps"]]
    elif kind in ("hello", "pair_eph") and "caps" in kept:
        peer = compat.side(name=str(kept.get("name") or ""), version=str(kept.get("version") or ""),
                           caps=list(kept.get("caps") or []), gen=int(kept.get("gen") or 0),
                           ports=list(kept.get("ports") or []), ready=True, has_gateway=bool(kept.get("gw")))
        out["peer"] = peer
        # рубеж сопряжения пригласившего тега (pairing.py: reserve_pair_hello); у pair_eph его нет
        old = kind == "hello" and ("quo1" not in peer["caps"] or compat.below_pair_floor(peer["version"]))
        out["pair_gate"] = "old" if old else "ok"
    elif kind == "pair_refused":
        # что принявший тега скажет своему администратору (client.py тега: событие refused → эта строка)
        import importlib
        notices = importlib.import_module("awgbot.bot.texts.reserve.notices")
        text = notices.refused_by_inviter(str(kept.get("reason") or ""))
        out["refusal"] = {"known": text != notices.refused_by_inviter(""), "text": text}
    return out


def _main(argv: list[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--tree", required=True)
    args = ap.parse_args(argv)
    tree = Path(args.tree).resolve()
    _prepare(tree)
    import importlib
    pp = importlib.import_module("awgbot.util.pairproto")
    compat = importlib.import_module("awgbot.domain.services.reserve.compat")
    for mod in (pp, compat):
        assert str(Path(mod.__file__).resolve()).startswith(str(tree)), f"модуль не из дерева тега: {mod.__file__}"
    requests = json.loads(sys.stdin.read())
    print(json.dumps([_one(pp, compat, r) for r in requests], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
