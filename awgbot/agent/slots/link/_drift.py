"""_drift.py — расхождение конфигурации шлюза по снимку канала: что канал сам
не закроет, одно событие на набор расхождений и тихий отбой.

Событие несёт данные, из которых шаблон собирает прежний текст: что разошлось
(имена, ключи, значения обеих сторон), отказ шлюза, адреса устройств
администратора группами с именами, обрезаны ли значения."""
from __future__ import annotations

import hashlib
import ipaddress
from typing import TYPE_CHECKING, Any, Optional

from awgbot.agent.kernel.transit import Notification
from awgbot.common import gwlink, listlink, nets
from awgbot.proto import events as ev
from awgbot.render.gateway import drift as _drift_words

if TYPE_CHECKING:
    from awgbot.agent.slots.link.ops import Link

DRIFT_NOTIFIED_KEY = "gw_drift_notified"
DRIFT_MAX_LINES = _drift_words.DRIFT_MAX_LINES      # строк на группу устройств в уведомлении; дальше «…и ещё N»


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
    """Одно событие на набор расхождений, которые канал сам не закроет;
    сошлось после него — один тихий отбой. Снимка нет — молчим: судить не по
    чему. Отметка «сказано» (подпись набора) пишется одной записью с событием;
    ответ — всегда `None` (прежняя форма: сказано событием)."""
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
            with m.store.tx():
                m.store.put(key, "")
                m.events.emit(ev.evt_gateway_config_drift_cleared, "", {"slot": _slot(m, g)})
        return None
    # подпись — по полным значениям обеих сторон и итогу отказа: строки
    # расхождения обрезаны и слились бы у длинных списков
    env, got = nb.gwlink_issued_env(g), snap["bundle"]
    src = [f"{k}={env.get(k, '')}|{' '.join(str(got.get(gwlink.snap_field(k), '')).split())}"
           for k, _h, _m, _t in left] + [str(nb.gwcfg_ack(g.id).get("hash") or "")]
    sig = hashlib.sha256("\n".join(src).encode()).hexdigest()
    if told == sig:
        return None
    fields = drift_fields(m, g, left, full)
    with m.store.tx():
        m.store.put(key, sig)
        m.events.emit(ev.evt_gateway_config_drift, "", fields)
    return None


def _slot(m: Link, g: Any) -> dict[str, Any]:
    return {"id": int(g.id), "name": str(m.p.h.gw_display(g))}


def drift_fields(m: Link, g: Any, left: list[Any], full: list[Any]) -> dict[str, Any]:
    """Поля события — то, из чего `text` собирает слова: строки расхождения, отказ
    шлюза, устройства администратора группами (адреса и имена — только когда они
    разошлись), «значения обрезаны» — ссылка на экран всего расхождения."""
    failed = m.p.nb.gwcfg_ack(g.id).get("failed") or {}
    why = "; ".join(failed.values())
    whole = {k: (mv, t) for k, _h, mv, t in full}
    out: dict[str, Any] = {"slot": _slot(m, g),
                           "changed": [str(h) for _k, h, _m, _t in left], "keys": [str(k) for k, _h, _m, _t in left],
                           "server": [str(mv) for _k, _h, mv, _t in left],
                           "gateway": [str(t) for _k, _h, _m, t in left]}
    if why:
        out["reason"] = why
    if any(whole.get(k, (mv, t)) != (mv, t) for k, _h, mv, t in left if k not in ("ADMIN_IPS", "link")):
        out["cut"] = True
    if any(k == "ADMIN_IPS" for k, _h, _m, _t in left):
        for name, (addrs, names) in zip(("admin_missing", "admin_alien", "admin_gone"), admin_groups(m, g)):
            out[name] = list(addrs)
            out[name + "_names"] = [names.get(a, "") for a in addrs]
    return out


def text(m: Link, g: Any, left: list[Any], full: list[Any]) -> str:
    """Текст уведомления: что разошлось — именами; отказ шлюза — второй
    строкой; устройства админа — группами по именам, прочее — «у сервера …,
    на шлюзе …». full — те же расхождения со значениями целиком: обрезанное
    значение в строке — повод дать ссылку на экран."""
    nb = m.p.nb
    link = m.p.h.gw_link(g)
    failed = nb.gwcfg_ack(g.id).get("failed") or {}
    why = "; ".join(failed.values())
    admin = m.p.h.drift_admin_lines(g) if any(k == "ADMIN_IPS" for k, _h, _m, _t in left) else []
    whole = {k: (mv, t) for k, _h, mv, t in full}
    cut = ""
    # устройства админа выводятся группами целиком (хвост группы — своя ссылка), конфиг линка значений не несёт
    if any(whole.get(k, (mv, t)) != (mv, t) for k, _h, mv, t in left if k not in ("ADMIN_IPS", "link")):
        # (ref — именованно: сторож слотовых ключей принял бы пару «строка, слот» за ключ состояния)
        cut = nb.link(listlink.build("drift", ref=g.id), "весь список")
    return _drift_words.drift_text(link, left, why, admin, cut)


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
    nb = m.p.nb

    def more(n: int) -> str:
        return str(nb.link(listlink.build("drift", ref=g.id), f"и ещё {n}"))

    out: list[str] = []
    words = (_drift_words.ADMIN_MISSING, _drift_words.ADMIN_ALIEN, _drift_words.ADMIN_GONE)
    for (addrs, names), group in zip(admin_groups(m, g), words):
        if addrs:
            cap = DRIFT_MAX_LINES if limit is None else (limit or len(addrs))
            out += _drift_words.admin_group(addrs, names, group, cap, more)
    return out


def admin_groups(m: Link, g: Any) -> list[tuple[list[str], dict[str, str]]]:
    """Три группы устройств администратора (адреса по порядку и имена по адресу):
    у сервера, но не на шлюзе; на шлюзе — живое устройство другого профиля; на
    шлюзе — удалённое (имя из истории). Адреса — из самого снимка (не больше 64)."""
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

    missing = sorted(want - have, key=ip_key)
    out: list[tuple[list[str], dict[str, str]]] = [(missing, rows.device_names_by_address(missing))]
    extra = sorted(have - want, key=ip_key)
    alive = rows.device_names_by_address(extra)      # адрес живёт у устройства другого профиля
    out.append(([a for a in extra if a in alive], alive))
    gone = [a for a in extra if a not in alive]
    out.append((gone, rows.archived_device_names_by_address(gone)))
    return out


def bundle_drift_notes(m: Link) -> list[Notification]:
    """Расхождение конфигурации шлюзов — только по снимку канала: что реально
    стоит на шлюзе против того, что ВПС выдал бы сейчас. Памяти о выдаче больше
    нет: канал обязателен, и настройки обвязки он довозит сам. Сказано —
    событиями (`note`); ответ — прежней формы, пустой перечень."""
    if not m.p.setup.routing_enabled():
        return []
    notes = []
    for g in m.p.rows.gateways():
        n = m.p.h.drift_note(g)
        if n is not None:
            notes.append(n)
    return notes
