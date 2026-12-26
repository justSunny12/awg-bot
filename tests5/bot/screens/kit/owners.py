"""Чей эталон: роль → раздел → семейства id. Раздел — файл эталонов (`<роль>/<раздел>.txt`), поэтому порции разных
разделов одного файла не делят. Семейство — id целиком или его начало до точки (`cl.link.rf` — это и `cl.link.rf`, и
`cl.link.rf.x`, но не `cl.link.rf_hidden`); из подходящих берётся самое длинное: `cl.link` — главной, `cl.link.rf` —
РФ-доступу.
"""
from __future__ import annotations

from collections.abc import Mapping

Table = Mapping[str, Mapping[str, tuple[str, ...]]]

OWNERS: Table = {
    "admin": {
        "main": ("adm.main", "adm.link", "adm.list", "adm.snap"),
        "profiles": ("adm.cl", "adm.clients", "adm.new", "adm.expiring", "adm.paged.expiring", "adm.link.cl",
                     "adm.link.extend", "adm.link.expiring", "adm.note.extend"),
        "devices": ("adm.dev", "adm.self", "adm.cl.add_device", "adm.link.dev"),
        "lists": ("adm.devices", "adm.unassigned", "adm.gen", "adm.self.gen_qr", "adm.self.gen_file",
                  "adm.self.gen_link", "adm.cl.devices", "adm.cl.gen_for", "adm.online", "adm.traffic", "adm.migration",
                  "adm.paged", "adm.link.online", "adm.link.unassigned", "adm.link.traffic", "adm.link.traffic_dev",
                  "adm.link.traffic_local", "adm.link.migration", "adm.link.migration_cl", "adm.note.unassigned"),
        "broadcast": ("adm.bc", "adm.snap.bc"),
        "rfaccess": ("adm.rf", "adm.snap.sites", "adm.snap.trace.sites"),
        "gateways": ("adm.gw", "adm.gtk", "adm.lk", "adm.join", "adm.rt", "adm.link.gw", "adm.link.gwcfg",
                     "adm.list.gwnets", "adm.list.gwpeers", "adm.list.peernets", "adm.snap.lan", "adm.snap.trace.lan"),
        "settings": ("adm.set", "adm.snap.nightly"),
        "mail": ("adm.set.email",),
        "firewall": ("adm.set.fw", "adm.list.drift", "adm.list.fwunres", "adm.snap.fw", "adm.snap.trace.fw"),
        "backups": ("adm.set.backup", "adm.restore", "adm.snap.restore"),
        "service": ("adm.set.svc", "adm.set.mig", "adm.set.mig_prep", "adm.set.dns.now", "adm.list.migdrop", "adm.snap.mig"),
        "updates": ("adm.upd", "adm.fleet", "adm.set.upd", "adm.link.upd"),
        "events": ("adm.ev",),
    },
    "client": {
        "start": ("cl.start", "cl.code"),
        "main": ("cl.main", "cl.hide", "cl.reply_cancel", "cl.link", "cl.list"),
        "devices": ("cl.dev", "cl.devices", "cl.add", "cl.gen", "cl.finisher", "cl.link.dev", "cl.link.dev_foreign",
                    "cl.note.added"),
        "guide": ("cl.guide", "cl.help"),
        "rfaccess": ("cl.rf", "cl.link.rf", "cl.link.rf_hidden", "cl.snap"),
        "subscription": ("cl.sub", "cl.pause", "cl.grace", "cl.link.sub", "cl.note.expiring", "cl.note.sub"),
    },
    "guest": {
        "start": ("gst.start", "gst.code"),
        "main": ("gst.main", "gst.refresh", "gst.hide", "gst.link", "gst.snap.menu"),
        "devices": ("gst.dev", "gst.devices", "gst.gen", "gst.finisher", "gst.delete", "gst.block", "gst.unblock",
                    "gst.link.dev"),
        "guide": ("gst.guide", "gst.help"),
        "rfaccess": ("gst.rf", "gst.link.rf", "gst.snap"),
    },
}


def owner(role: str, sid: str, table: Table = OWNERS) -> str:
    """Раздел эталона `sid` роли; ничей или спорный — ошибка."""
    fits = [(len(p), section) for section, families in table[role].items() for p in families
            if sid == p or sid.startswith(p + ".")]
    assert fits, f"{role}: у эталона {sid} нет раздела — впиши семейство в kit/owners.py"
    top = max(n for n, _ in fits)
    found = {section for n, section in fits if n == top}
    assert len(found) == 1, f"{role}: эталон {sid} у двух разделов — {sorted(found)}"
    return found.pop()


__all__ = ["OWNERS", "Table", "owner"]
