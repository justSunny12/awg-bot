"""_accept.py — верный код, фиксация и возврат.

Верный код: строка слота — новое устройство «Шлюз N» или своё (новый слот),
замена устройства в слоте, «🔁 Настроить заново» (то же устройство); снимок,
сессия и документ прежнего устройства — вон; join_ok — секреты под
SecretBox(Kp); смена ключей `auto=join` (постоянные ключи, PSK, Jc…H4, I1).
Фиксация — hello новым ключом (смена ключей слота): штампа сопряжения в конфиге
больше нет — карантин снят, `.join-prev` прочь. Итог — `join_done` от агента,
уже полного (или `installed` нового агента), — «шлюз подключён».

Возврат (отмена, срок, третий неверный код) — сразу: новый слот — линк
снимается (первый слот — новые случайные ключи, как при снятии слота), замена
— `.join-prev` на место; слушатель на адресе закрывается со следующим
`ensure`, файервол перерисовывается. Возврат по сроку и по «не доведено» говорит
администратору событием (`_say`) в той же транзакции, что снятие записи.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from awgbot.agent.kernel import joinsas
from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.slots.join import _say
from awgbot.agent.slots.join._ports import PolicyError
from awgbot.agent.slots.join.live import _LOCK, live, live_set, log, new_device_name, slot_of
from awgbot.common import idwire
from awgbot.common.gwchan import id1
from awgbot.common.gwchan.gwcfg import CfgError

if TYPE_CHECKING:
    from awgbot.agent.slots.join.ops import Join

Rec = dict[str, Any]


def accept(j: "Join", slot_id: int) -> None:
    """Строка слота и устройство — по виду сопряжения; затем смена ключей
    без вопроса. Зовёт ввод кода под замком сопряжения."""
    st = j.get(slot_id)
    admin = j.p.identity.admin()
    if not st or admin is None:
        raise ServiceError("Сопряжения нет")
    kind = st.get("kind")
    gw = j.p.slots.gateway(slot_id)
    dev_id = st.get("device")
    made = 0
    if kind in ("new", "replace") and (dev_id == "new" or dev_id is None):
        name = st.get("name") if kind == "new" else ""
        dc = j.p.devices.add(admin.id, name or new_device_name(slot_id))
        dev_id = made = dc.device_id
    dev = j.p.devices.get(int(dev_id)) if dev_id not in (None, "new") else None
    if dev is None:
        raise ServiceError("Устройство слота не найдено")
    if dev.routing_on:
        j.p.slots.set_routing_device(dev.id, False)      # шлюзу РФ-доступ не нужен никогда
    if kind == "new":
        j.p.slots.slot_add(dev.id, st["link_if"], int(st["port"]), st["cidr"], slot=int(slot_id))
    elif gw is not None and kind == "replace" and gw.device_id != dev.id:
        j.p.slots.device_replace(gw.id, dev.id)
    elif gw is not None:
        j.p.slots.link_forget(gw.id)                     # снимок, сессия, документ прежней установки — вон
    # эфемерный ключ шлюза, чей код ввели: после кода сессия — только с ним
    st.update(state="accepted", device=dev.id, eph=str(live(slot_id).get("eph") or ""),
              accepted_at=j.clock.moment())
    if made:
        st["made"] = int(made)                           # заведено кодом — возврат его снимет
    token = j.p.slots.bot_token(int(slot_id))
    if st.get("bot") == "off":
        # «без бота» при подключении: токен слота (если стоял) — прочь с сервера,
        # решение — шлюзу разделом документа
        j.p.slots.bot_choice(int(slot_id), True)
    elif token:
        # токен бота, введённый при подключении (или стоявший у слота), — шлюзу
        # разделом token документа: у новой установки другого пути к нему нет
        j.p.slots.token_mark(int(slot_id), token)
        j.p.slots.bot_choice(int(slot_id), False)        # прежнее «без бота» слота этим токеном снято
    elif kind == "new":
        j.p.slots.bot_choice(int(slot_id), False)        # новый слот: решение о прежнем слоте с этим номером — не о нём
    j.save(slot_id, st)
    try:
        j.p.slots.rekey_stage(int(slot_id), auto="join")
    except ServiceError as e:
        log.warning("сопряжение: слот %s — смена ключей после кода не начата: %s", slot_id, e)
    log.info("сопряжение: слот %s — код верный (%s)", slot_id, kind)


def next_body(j: "Join", slot_id: int) -> Rec | None:
    """link_next сессии сопряжения после верного кода. Смены ключей нет
    (снята сроком переключения или перезапуском сервера посреди неё) —
    заводится заново: иначе сопряжение ждало бы до отката."""
    nxt = j.p.slots.rekey_next_body(slot_id)
    if not nxt and j.get(slot_id).get("state") == "accepted" and not j.p.slots.rekey(slot_id):
        try:
            j.p.slots.rekey_stage(int(slot_id), auto="join")
        except ServiceError as e:
            log.warning("сопряжение: слот %s — смена ключей после кода не начата заново: %s", slot_id, e)
            return None
        nxt = j.p.slots.rekey_next_body(slot_id)
    return _seal_next(slot_id, nxt)


def _seal_next(slot_id: int, nxt: Rec | None) -> Rec | None:
    """Конфиг новых ключей в сессии сопряжения — под ключом сопряжения Kp:
    ключ канала этой сессии выводится из закрытого ключа токена, и
    держатель токена, перетянувший endpoint пира на себя, прочёл бы
    постоянный ключ слота. Ключа сопряжения нет (сессии нет) — не шлём."""
    if not nxt:
        return nxt
    kp = live(slot_id).get("kp")
    if not kp:
        return None
    out = {k: v for k, v in nxt.items() if k != "conf"}
    out["box"] = joinsas.seal(kp, {"conf": nxt["conf"]})
    return out


def ok_body(j: "Join", slot_id: int) -> Rec:
    """Тело join_ok живой сессии под ключом сопряжения: администратор сервера —
    описателем (его привязки; шлюз применяет их сразу — сопряжение и есть
    момент доверия), адаптеры сервера, номер и имя слота. Описатель не по форме
    (привязок больше предела — едут первые; запись, которую шлюз отвергнет) —
    ответа нет: шлюз без администратора хуже несостоявшегося сопряжения."""
    cur = live(slot_id)
    st = j.get(slot_id)
    if not cur.get("kp") or not st:
        return {}
    c = j.p.conf()
    box = {"admin": list(c.admin)[:idwire.MAX], "server_adapters": list(c.adapters),
           "slot": int(slot_id), "name": str(st.get("name") or "")[:64]}
    try:
        id1.check_join_box(box)
    except CfgError as e:
        log.warning("сопряжение: слот %s — ответ не собран: %s", slot_id, e)
        return {}
    return {"box": joinsas.seal(cur["kp"], box)}


def linked(j: "Join", slot_id: int) -> None:
    """Смена ключей после кода зафиксирована (hello новым ключом): штампа
    нет — карантин снят; прежние ключи замены прочь; маршрут слота."""
    with _LOCK:
        st = j.get(slot_id)
        if st.get("state") != "accepted":
            return
        gw = j.p.slots.gateway(slot_id)
        if gw is not None and st.get("kind") != "new":
            try:
                j.p.host.link_script("--join-drop", j.p.slots.env(gw))
            except ServiceError as e:
                log.warning("сопряжение: слот %s — .join-prev не убран: %s", slot_id, e)
        st["state"] = "linked"
        st["linked_at"] = j.clock.moment()
        j.save(slot_id, st)
        live_set(slot_id, None)
    j.p.slots.firewall_refresh()
    try:
        j.p.host.invalidate_self_check()
        j.p.slots.ensure_policy()
    except PolicyError as e:
        log.warning("сопряжение: обвязка слота %s не доведена: %s", slot_id, e)
    j.p.slots.channel_touch()
    log.info("сопряжение: слот %s на постоянных ключах — карантин снят", slot_id)


def installed(j: "Join", slot_id: int, join_id: str = "") -> Rec:
    """Агент подключённого шлюза сказал «установлен» или join_done —
    сопряжение доведено: запись снимается, возвращается (для итога «шлюз подключён»); не
    было (или id другого сопряжения) — пусто."""
    with _LOCK:
        st = j.get(slot_id)
        if st.get("state") not in ("linked", "accepted") or (join_id and st.get("id") != join_id):
            return {}
        j.save(slot_id, {})
        return st


def done_info(j: "Join", slot_id: int) -> tuple[str, str]:
    """(версия агента из снимка, имя бота шлюза) для итога «шлюз подключён»."""
    snap = j.p.slots.snapshot(int(slot_id)) or {}
    me = j.p.slots.bot_identity(int(slot_id)) or {}
    return str(snap.get("agent_version") or "").lstrip("v"), str(me.get("username") or "")


def revert(j: "Join", slot_id: int, why: str) -> str:
    """Интерфейс под токен — прочь сразу: новый слот — линк снят
    (первый — новые случайные ключи), замена — прежние ключи на место.
    "" — сделано, запись снята; иначе причина отказа: запись остаётся
    «closing», такт сопряжений повторит, человеку — честно."""
    with _LOCK:
        st = j.get(slot_id)
        if not st:
            return ""
        live_set(slot_id, None)
        st["state"] = "closing"
        st.setdefault("why", why)
        j.save(slot_id, st)
    slot = slot_of(st)
    err = ""
    try:
        if st.get("kind") == "new":
            if j.p.slots.gateway(slot_id) is not None:
                # код был верный, а смена ключей не встала (срок accepted):
                # строка слота, заведённая кодом, — прочь вместе с линком
                _drop_new_row(j, slot_id)
            _drop_made(j, st)
            if int(slot_id) == 1:
                j.p.host.link_script("--rekey", j.p.slots.env(slot))
            else:
                j.p.host.link_script("--rollback", j.p.slots.env(slot))
                try:
                    j.p.host.drop_policy(int(slot_id), st["link_if"])
                except PolicyError:
                    pass
        else:
            if j.p.slots.rekey(int(slot_id)):
                j.p.slots.rekey_abort(j.p.slots.gateway(slot_id) or slot)   # смена после кода — снята
            j.p.host.link_script("--join-revert", j.p.slots.env(slot))
            gw = j.p.slots.gateway(slot_id)
            prev = int(st.get("prev_device") or 0)
            if gw is not None and prev and gw.device_id != prev and j.p.devices.get(prev) is not None:
                # код был верный (устройство уже заменено), а смена ключей не
                # встала: линк — прежнему устройству, и слот — ему же
                j.p.slots.link_forget(gw.id)
                j.p.slots.update(gw.id, device_id=prev)
            _drop_made(j, st)
            try:
                j.p.slots.ensure_policy()
            except PolicyError as e:
                log.warning("сопряжение: политика слота %s не вернулась: %s", slot_id, e)
            j.p.slots.channel_touch()
    except ServiceError as e:
        err = str(e)
        log.warning("сопряжение: слот %s — интерфейс под токен не снят: %s", slot_id, e)
    if not err:
        with _LOCK:
            if j.get(slot_id).get("id") == st.get("id"):
                with j.store.tx():
                    j.save(slot_id, {})
                    _say.after_revert(j, st, why)
            else:
                _say.after_revert(j, st, why)            # запись сменилась, а возврат этой — сделан
    j.p.slots.firewall_refresh()
    log.info("сопряжение: слот %s — %s (%s)", slot_id, "закрыто" if not err else "возврат не удался", why)
    return err


def _drop_made(j: "Join", st: Rec) -> None:
    """Устройство «Шлюз N», заведённое верным кодом, — прочь вместе с
    недоведённым сопряжением: в списке администратора не остаётся пира-сироты.
    Отказ — в журнал: линк важнее, устройство администратор снимет сам."""
    made = int(st.get("made") or 0)
    if not made or j.p.devices.get(made) is None or j.p.slots.by_device(made) is not None:
        return
    try:
        j.p.devices.remove(made)
    except ServiceError as e:
        log.warning("сопряжение: устройство %s, заведённое кодом, не снято: %s", made, e)


def _drop_new_row(j: "Join", slot_id: int) -> None:
    """Строка нового слота, заведённая верным кодом, — прочь (сопряжение не
    доведено); устройство, заведённое кодом, снимает `_drop_made`."""
    gw = j.p.slots.gateway(slot_id)
    if gw is None:
        return
    j.p.slots.rekey_abort(gw)
    j.p.slots.link_forget(gw.id)
    j.p.slots.slot_forget(gw.id)
    j.p.slots.delete(gw.id)
