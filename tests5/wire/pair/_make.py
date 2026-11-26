"""Образцы слов канала пары и гостевого канала — по одному на вид, со всеми необязательными полями (`full`) и
без них (`bare`). Значения — по типам договора (`wire/pair/*.py`, `wire/quorum/words.py`).
"""
from __future__ import annotations

import base64
import dataclasses
from typing import Any

from awgbot.agent.wire.pair import guest as g, jrn as j, st as s, words as w
from awgbot.agent.wire.quorum import timing as qt, words as q

E = "0123456789abcdef"                    # эпизод
H16 = "fedcba9876543210"
H64 = "ab" * 32
AT = "2026-11-19T12:00:00+03:00"
KEY = base64.b64encode(b"\x02" * 32).decode()
BLOB = "cd" * 40
TD = qt.TimingDigits(probe_seconds=15, yes_window_seconds=27, down_seconds=15, up_seconds=55, unfence_seconds=30,
                     ask_repeat_seconds=4, vote_seconds=15, pledge_seconds=30, pause_seconds=300, tie_seconds=90,
                     tie_clear_seconds=60)
ADMIN = ({"p": "telegram", "s": "100000001", "h": "admin_one"},)
INFO = q.ProbeInfo(hs=3, flow=True, at=AT)
PROBE = q.ProbeParams(addr="169.254.88.130", priv=KEY, opts=(q.AwgOpt("Jc", "4"),), peer_pub=KEY, psk=KEY,
                      allowed="169.254.88.1", endpoint="10.99.1.1:51820")


def st_full() -> s.St:
    return s.St(
        ready=True, name="Alpha", version="5.0.0", gen=2, ports=(51820, 51821), host="vpn.example.org",
        you="203.0.113.9", admin=ADMIN, admin_opened=True, gw=True, tg_path=True, out="home", inn="serving",
        ep=E, pkg=s.StPkg(gen=3, fp=H64), healthy=True, can_return=True, online=4, mem_free=512,
        in_kind="dead", in_by="share", in_tg="wait", in_keep=s.StKeep(k="record", why="dns_api", at=AT),
        zone="memory", zone_need=600, zone_free=300,
        jrn=s.StJrn(on=True,
                    mine=s.StJrnMine(line="la", e=4, holder="self", applied=10, acked=9, c9=s.StMark(e=4, upto=8),
                                     gj_moved=s.StMark(e=3, upto=2), dropped=s.StDropped(e=4, n=2)),
                    keep=s.StJrnKeep(line="lb", e=2, last=5, snap_i=1, size=100, snap=True, cnt_bn=3, gap=1, gj_e=2,
                                     gj_last=4, guest_e=2, guest_fork=3, guest_last=5, guest_cut=AT)),
        quo=s.StQuo(l="a", g=2, members=("a", "b", "a3"), active=False, why=("timing:up", "release"), port=8789, tm=TD),
        rfp=s.StRfp(offer=False, why="no_gw", use=AT), exposed=s.StExposed(share=1, code=2), tg_pult=AT)


def _bare_of(word: Any) -> Any:
    """Тот же вид без необязательных полей (поля с умолчанием `None` — на `None`)."""
    changes = {f.name: None for f in dataclasses.fields(word) if f.default is None}
    return dataclasses.replace(word, **changes)


def pair_words() -> dict[str, Any]:
    zs = w.ZoneSide(slot=3, pub=KEY, host="vpn.example.org", port=51820, cidr="10.99.2.0/30", chan=8787,
                    obf=(w.AwgParam("Jc", "4"), w.AwgParam("H1", "100-200")))
    return {
        "hello": w.Hello(version="5.0.0", line="5.0.0"),
        "need_release": w.NeedRelease(need="5.1.0", line="5.0.0"),
        "pair_hello": w.PairHello(pair=E, eph=H64, name="Beta", version="5.0.0", line="5.0.0", gen=2,
                                  ports=(51820,), bot="beta_bot", gw=True),
        "pair_eph": w.PairEph(eph=H64, name="Alpha", version="5.0.0", line="5.0.0", gen=2, ports=(51820, 443),
                              bot="", gw=False),
        "pair_wrong": w.PairWrong(left=2),
        "pair_refused": w.PairRefused(code="awg_gen"),
        "pair_ok": w.PairOk(sealed=BLOB),
        "pair_admin": w.PairAdmin(sealed=BLOB),
        "st": st_full(),
        "ping": w.Ping(n=H16),
        "pong": w.Pong(n=H16),
        "ack": w.Ack(ep=E, n=3),
        "slots": w.Slots(slots=(w.ZoneAsk(slot=3, pub=KEY, psk=KEY),)),
        "slots_ok": w.SlotsOk(slots=(zs,)),
        "blocks": w.Blocks(addrs=("10.8.0.5", "10.8.0.6")),
        "gone": w.Gone(),
        "pkg": w.Pkg(gen=3, fp=H64, i=1, n=2, blob=BLOB, mf=H16, db_size=4096,
                     jrn=w.PkgJrn(line="la", e=4, i=10, cb=2, reset=False)),
        "pkg_ok": w.PkgOk(gen=3, fp=H64),
        "pkg_bad": w.PkgBad(gen=3, code="print"),
        "go_req": w.GoReq(ep=E, n=1, gen=3, kind="button", ttl=120),
        "open_eph": w.OpenEph(ep=E, n=1, gen=3, eph=H64, oid=H16),
        "go": w.Go(ep=E, n=2, gen=3, kind="dead", sealed=BLOB, oid=H16, ttl=60),
        "up": w.Up(ep=E, n=2, oid=H16),
        "down": w.Down(ep=E, n=3, code="blocked", sub="direction", detail="dnsmasq exited", rec=True),
        "released": w.Released(ep=E, n=4, gen=3, i=0, parts=0, blob="", epoch=5, last=10, unmoved=1),
        "taken": w.Taken(ep=E, n=3, oid=H16),
        "back_req": w.BackReq(ep=E, n=1),
        "back": w.Back(ep=E, n=2),
        "relay": w.Relay(ep=E, n=3, until=AT),
        "wiped": w.Wiped(ep=E, n=4),
        "evict": w.Evict(ep=E, n=1),
        "resume": w.Resume(ep=E, n=5),
        "pult_back": w.PultBack(ep=E, n=6, at=AT),
        "ask": w.Ask(since=AT, kind="rf"),
        "ask_no": w.AskNo(reason="busy"),
        "qmem": q.QMem(l="a", g=2, members=("a", "b", "a3")),
        "qmem_ok": q.QMemOk(l="a", g=2),
        "qprobe": q.QProbe(l="a", g=2, probe=PROBE),
        "qkeys": q.QKeys(l="a", m_gen=1, x=3, c_gen=1, cy=H64, cbox=BLOB, mf=H16, q_gen=1, thr=2, y=H64, qbox=BLOB,
                         qf=H16),
        "qkeys_ok": q.QKeysOk(l="a", m_gen=1, c_gen=1, mf=H16, q_gen=1, qf=H16),
        "qview": q.QView(l="a", g=2, w="uns", since=AT, e=4, t="r", i=INFO),
        "qstate": q.QState(l="b", e=4, holder="peer", r="follower"),
        "qpause": q.QPause(l="a", until=AT, dur=300),
        "jev": j.JEv(line="la", e=4, frm=10, n=2, blob=BLOB),
        "jack": j.JAck(line="la", i=11),
        "jneed": j.JNeed(line="la", frm=5),
        "jstale": j.JStale(line="la", e=3, fork=7, cut=AT),
        "jcnt": j.JCnt(line="la", side="a", s=2, blob=BLOB),
        "jcack": j.JCAck(line="la", side="b", s=2),
        "jtail": j.JTail(line="la", e=4, fork=7, part=0, parts=1, blob=BLOB),
        "jtail_ok": j.JTailOk(line="la", e=4, fork=7, moved=3, disputed_n=1, more=0, part=0, parts=1, blob=BLOB),
        "jc9none": j.JC9None(line="la", e=4, last=9),
    }


def guest_words() -> dict[str, Any]:
    return {
        "hello": g.GwHello(slot=3, version="5.0.0", line="5.0.0"),
        "need_release": w.NeedRelease(need="5.1.0", line="5.1.0"),
        "state": g.GwState(state="serving", move=2, reason="dead", e=4, why="open_failed"),
        "ping": g.GwPing(n=H16),
        "pong": g.GwPong(n=H16),
        "addr": g.GwAddr(ip="203.0.113.9"),
        "qview": q.QView(l="a", g=2, w="see", since=AT, e=4, n=7),
        "qask": q.QAsk(l="a", g=2, e=4, n=7),
        "qtake": q.QTake(l="a", e=5, n=7, how="vote"),
        "qtake_ok": q.QTakeOk(l="a", e=5, n=7),
        "qtake_no": q.QTakeNo(l="a", e=5, n=7, why="seen"),
        "qrel": q.QRel(l="a", e=5),
        "qneed": q.QNeed(l="a", q_gen=1, since=AT, qf=H16),
        "qshare": q.QShare(l="a", q_gen=1, x=3, y=H64, qf=H16),
        "qpause": q.QPause(l="a", until=AT, dur=0),
        "qstate": q.QState(l="a", e=5, holder="self", r="holder"),
    }


def bare(word: Any) -> Any:
    return _bare_of(word)
