"""_drift.py — расхождение конфигурации шлюза по снимку канала: что канал сам
не закроет, одно уведомление на набор расхождений и тихий отбой."""
from __future__ import annotations

import hashlib
import html
import ipaddress
from typing import TYPE_CHECKING, Any, Optional

from awgbot.agent.kernel.transit import Notification
from awgbot.common import gwlink, listlink, nets
from awgbot.proto import events as ev

if TYPE_CHECKING:
    from awgbot.agent.slots.link.ops import Link

DRIFT_NOTIFIED_KEY = "gw_drift_notified"
DRIFT_MAX_LINES = 20                  # строк на группу устройств в уведомлении; дальше «…и ещё N»


def pending(m: Link, g: Any, items: list[Any]) -> list[Any]:
    """Что из расхождения по снимку канал сам не закроет.

    Канал обязателен, и о доставке решает он: документ конфигурации уходит
    слоту при каждом подключении. Поэтому пока шлюз не на связи — молчим,
    сколько бы он ни молчал (расхождение всё это время видно в карточке),
    а на связи ждём итога доставки. Остаётся то, что шлюз отверг в ответе
    на текущий документ (ответ несёт отпечаток документа — иначе старый
    отказ сошёл бы за отказ на новое)."""
    nb = m.p.nb
    if not nb.gwlink_session(g.id):
        return []
    ack = nb.gwcfg_ack(g.id)
    if not ack or ack.get("retry") or ack.get("hash") != nb.gwcfg_doc(g)["hash"] or not ack.get("failed"):
        return []                                 # нет ответа, временный отказ или ответ на прежний документ
    failed = ack["failed"]
    out = [it for it in items if "env" in failed or "*" in failed]
    if "link" in failed:
        out.append(("link", "конфиг линка", "", ""))
    return out


def note(m: Link, g: Any) -> Optional[Notification]:
    """Одно уведомление на набор расхождений, которые канал сам не закроет;
    сошлось после уведомления — один тихий отбой. Снимка нет — молчим:
    судить не по чему."""
    nb = m.p.nb
    snap = nb.gwlink_snapshot(g.id)
    if not isinstance(snap.get("bundle"), dict):
        return None
    # один сбор: значения целиком — для экрана и подписи, обрезанные — в уведомление
    full = nb.gwlink_config_drift_items(g, cut=False)
    items = [(k, h, nb.cut(mv), nb.cut(t)) for k, h, mv, t in full]
    key = m.slot_key(DRIFT_NOTIFIED_KEY, g.id)
    told = m.store.get(key) or ""
    # отказ бывает и без расхождения в bundle (конфиг линка)
    left = m.p.h.drift_pending(g, items)
    if not left:
        if not items and told:
            m.store.put(key, "")
            return Notification(m.p.setup.admin_id(), f"✅ {m.p.h.gw_link(g)}: конфигурация актуализирована",
                                kind=ev.evt_gateway_config_drift_cleared)
        return None
    # подпись — по полным значениям обеих сторон и итогу отказа: строки
    # расхождения обрезаны и слились бы у длинных списков
    env, got = nb.gwlink_issued_env(g), snap["bundle"]
    src = [f"{k}={env.get(k, '')}|{' '.join(str(got.get(gwlink.snap_field(k), '')).split())}"
           for k, _h, _m, _t in left] + [str(nb.gwcfg_ack(g.id).get("hash") or "")]
    sig = hashlib.sha256("\n".join(src).encode()).hexdigest()
    if told == sig:
        return None
    m.store.put(key, sig)
    return Notification(m.p.setup.admin_id(), m.p.h.drift_text(g, left, full), kind=ev.evt_gateway_config_drift)


def text(m: Link, g: Any, left: list[Any], full: list[Any]) -> str:
    """Текст уведомления: что разошлось — именами; отказ шлюза — второй
    строкой; устройства админа — группами по именам, прочее — «у сервера …,
    на шлюзе …». full — те же расхождения со значениями целиком: обрезанное
    значение в строке — повод дать ссылку на экран."""
    nb = m.p.nb
    names = ", ".join(html.escape(human, quote=False) for _k, human, _m, _t in left)
    lines = [f"🛰 {m.p.h.gw_link(g)}: конфигурация неактуальна — {names}"]
    failed = nb.gwcfg_ack(g.id).get("failed") or {}
    why = "; ".join(failed.values())
    if why:
        lines.append(f"Шлюз не применил: {html.escape(why, quote=False)}")
    for key, human, mine, theirs in left:
        if key == "ADMIN_IPS":
            lines += m.p.h.drift_admin_lines(g)
        elif key == "link":
            continue                                  # конфиг линка назван в заголовке, значений у него нет
        else:
            lines.append(nb.drift_lines([(key, human, mine, theirs)], html=True)[0])
    whole = {k: (mv, t) for k, _h, mv, t in full}
    # устройства админа выводятся группами целиком (хвост группы — своя ссылка), конфиг линка значений не несёт
    if any(whole.get(k, (mv, t)) != (mv, t) for k, _h, mv, t in left if k not in ("ADMIN_IPS", "link")):
        # значения обрезаны до 160 знаков — молча не режем: целиком на экране расхождения
        # (ref — именованно: сторож слотовых ключей принял бы пару «строка, слот» за ключ состояния)
        lines.append("Значения целиком — " + nb.link(listlink.build("drift", ref=g.id), "весь список"))
    return "\n".join(lines)


def view(m: Link, slot_id: int) -> dict[str, Any]:
    """Расхождение целиком — экрану «весь список» (`list-drift-<слот>`): значения
    без обрезки, устройства админа группами без предела; {'name', 'lines', 'n'}
    (n — число расхождений). Слота нет — ServiceError."""
    nb = m.p.nb
    g = m.p.h.gw_slot(int(slot_id))
    items = nb.gwlink_config_drift_items(g, cut=False)
    lines: list[str] = []
    for key, human, mine, theirs in items:
        if key == "ADMIN_IPS":
            lines += m.p.h.drift_admin_lines(g, limit=0)
        else:
            lines.append(nb.drift_lines([(key, human, mine, theirs)], html=True)[0])
    return {"name": m.p.h.gw_display(g), "lines": lines, "n": len(items)}


def admin_lines(m: Link, g: Any, limit: int | None = None) -> list[str]:
    """Разница по устройствам админа — строка на устройство: «у сервера, нет на
    шлюзе» — имена из devices по адресу; «на шлюзе, нет у сервера» — либо
    живое устройство другого профиля (адрес передан), либо удалённое — имя из
    истории, нет имени — только адрес. Адреса — из самого снимка, не из
    обрезанной строки расхождения; группа длиннее предела — «…и ещё N»
    ссылкой на экран со всем расхождением (limit=0 — без предела)."""
    nb, rows = m.p.nb, m.p.rows
    snap = nb.gwlink_snapshot(g.id)
    got: Any = snap.get("bundle") if isinstance(snap.get("bundle"), dict) else {}
    want = set(nb.gwlink_issued_env(g)["ADMIN_IPS"].split())
    have = {t for t in str(got.get(gwlink.snap_field("ADMIN_IPS"), "")).split()[:64] if nets.is_ipv4(t.split("/")[0])}

    def ip_key(a: str) -> tuple[int, int]:
        try:
            return (0, int(ipaddress.ip_address(a.split("/")[0])))
        except ValueError:
            return (1, 0)

    def line(addr: str, name: str) -> str:
        code = f"<code>{html.escape(addr, quote=False)}</code>"
        return f" · {html.escape(name, quote=False)} ({code})" if name else f" · {code}"

    def group(addrs: list[str], names: dict[str, str], one: str, many: str) -> list[str]:
        if not addrs:
            return []
        cap = DRIFT_MAX_LINES if limit is None else (limit or len(addrs))
        out_rows = [one if len(addrs) == 1 else many]
        out_rows += [line(a, names.get(a, "")) for a in addrs[:cap]]
        if len(addrs) > cap:
            out_rows.append(" · … " + nb.link(listlink.build("drift", ref=g.id), f"и ещё {len(addrs) - cap}"))
        return out_rows

    missing = sorted(want - have, key=ip_key)
    out = group(missing, rows.device_names_by_address(missing),
                "На шлюзе не помечено как устройство администратора:", "На шлюзе не помечены как устройства администратора:")
    extra = sorted(have - want, key=ip_key)
    alive = rows.device_names_by_address(extra)      # адрес живёт у устройства другого профиля
    out += group([a for a in extra if a in alive], alive,
                 "На шлюзе как устройство администратора помечено устройство другого профиля:",
                 "На шлюзе как устройства администратора помечены устройства других профилей:")
    gone = [a for a in extra if a not in alive]
    out += group(gone, rows.archived_device_names_by_address(gone),
                 "На шлюзе как устройство администратора помечено удалённое устройство:",
                 "На шлюзе как устройства администратора помечены удалённые устройства:")
    return out


def bundle_drift_notes(m: Link) -> list[Notification]:
    """Уведомления о расхождении конфигурации шлюзов — только по снимку канала:
    что реально стоит на шлюзе против того, что ВПС выдал бы сейчас. Памяти о
    выдаче больше нет: канал обязателен, и настройки обвязки он довозит сам."""
    if not m.p.setup.routing_enabled():
        return []
    notes = []
    for g in m.p.rows.gateways():
        n = m.p.h.drift_note(g)
        if n is not None:
            notes.append(n)
    return notes
