"""regional.py — тексты событий РФ-доступа (маршрутизации через шлюзы): шлюз
лёг, ожил, переключён, резервный шлюз, источники списков, обвязка на сервере,
выдача и отзыв доступа владельцу и держателям его устройств.

Слова те же, что у прежних функций текста (`agent/routing/_texts`,
`render/routing`): там они теперь берутся отсюда. Имя шлюза — меткой ссылки на
карточку слота; в событии имя слота — как на экранах: имя и подпись.
"""
from __future__ import annotations

from typing import Any, Final, Mapping, Sequence

from awgbot.proto import events as ev
from awgbot.render import routing as _access
from awgbot.render.events import Shown, ref, template
from awgbot.render.words import entity, esc_blank as esc, esc_q, gw_link, items, lines, os_line, text

# вердикт замера «шлюз отвечает, наружу не пройти» — слово фасада зондов
PROBE_NO_PATH: Final = "path"
CARD: Final = "в карточке шлюза"


def _e(s: Any) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


INFRA_BAD: Final = (
    "🚨 РФ-доступ не работает: {what}\n{err}\n"
    "Если речь о резолвере (<code>awgbot-dns</code>) — у пользователей сейчас нет DNS вообще, и выглядит это как "
    "«интернет работает через раз»: уже отрезолвленное ходит, новое — нет. "
    "Проверь <code>systemctl status awgbot-dns</code> и "
    "<code>/etc/awgbot-dns/conf.d/awgbot-routing.conf</code>")
# что не применилось — по операции службы хоста; прочее — общим словом
INFRA_OPS: Final[Mapping[str, str]] = {
    "route.domains_put": "резолвер не принял списки доменов", "route.rules_put": "правила маркировки не встали",
    "route.hooks_put": "маркировка трафика не включилась", "route.src_put": "наборы устройств не записаны",
    "route.dst_ensure": "наборы адресов не заведены",
}
INFRA_ANY: Final = "обвязка на сервере не применилась"
INFRA_OK: Final = "🟢 РФ-доступ снова работает"
SRC_STALE: Final = (
    "⚠️ Источник списков маршрутизации замолчал:\n<code>{url}</code>\n\n"
    "Раньше он отдавал {n} записей, сейчас отвечает пустым. Прежний список "
    "продолжает работать, но обновляться перестал: новые заблокированные ресурсы "
    "в него уже не попадут. Проверь, не переехал ли файл")
SRC_DOWN: Final = (
    "⚠️ Источник списков маршрутизации не отвечает:\n<code>{url}</code>\n\n"
    "{err}"
    "Так ответили все {tries} попытки подряд. Файл может быть цел — до него не "
    "дошли мы. Прежний список продолжает работать, но обновляться перестал: "
    "новые заблокированные ресурсы в него уже не попадут. Лимит запросов и "
    "таймаут обычно проходят сами; скажу, когда источник ответит снова")
SRC_GONE: Final = (
    "⚠️ Источника списков маршрутизации нет по адресу:\n<code>{url}</code>\n\n"
    "{err}"
    "Так ответили все {tries} попытки подряд — файл переехал или удалён, само "
    "это не пройдёт. Прежний список продолжает работать, но обновляться "
    "перестал: новые заблокированные ресурсы в него уже не попадут. Новый адрес "
    "прописывается в <code>app.routing.lists_home_urls</code>")
SRC_OK: Final = (
    "🟢 Источник списков маршрутизации снова отдаёт данные:\n<code>{url}</code>\n\n"
    "Записей в ответе: {n}. Списки опять обновляются")


def effect_line() -> str:
    """Что именно почувствуют пользователи, пока маркировка снята.

    Отказ мягкий: через шлюз идут только российские сервисы, всё прочее и так
    шло мимо. Раньше, в упразднённой обратной модели, тот же отвал означал
    «у людей пропал интернет» — и текст был другой.
    """
    return ("РФ-доступ недоступен: российские сервисы временно "
            "открываются с зарубежного адреса и могут ругаться. Всё остальное и так "
            "шло мимо шлюза — на него это не влияет")


def standby_also_down(links: Sequence[str]) -> str:
    # безымянный назван «Шлюз N» — здесь он посреди фразы
    named = [f"шлюз{x[4:]}" if x.startswith("Шлюз") else x for x in links]
    return f"Резервный {', '.join(named)} тоже не отвечает"


def _unavailable(verdict: str, link: str | None, also: Sequence[str]) -> str:
    """Несущий шлюз не проходит замер, переложить некуда: те же слова, что у замера при включении доступа (замер
    видит одно и то же — трафик наружу не проходит); резервные, которые тоже лежат, — второй строкой: они
    объясняют, почему трафик не переложен."""
    head = _access.gateway_warning(verdict, at_start=False, gw=link or "", ok="ok", no_path=PROBE_NO_PATH)
    return lines(head, standby_also_down(also) if also else "")


def gw_down(link: str | None, *, also: Sequence[str] = ()) -> str:
    """Активный шлюз не пропускает трафик наружу. `link` — его имя готовой разметкой (`None` — не назван: «Шлюз
    РФ-доступа»); `also` — резервные, которые тоже лежат."""
    return _unavailable("down", link, also)


def gw_no_path(link: str | None, *, also: Sequence[str] = ()) -> str:
    """Активный шлюз отвечает, а интернета за ним нет — чинить на самом шлюзе."""
    return _unavailable(PROBE_NO_PATH, link, also)


def gw_line(link: str | None, *, also: Sequence[str] = ()) -> str:
    """Несущий трафик шлюз стал другой линии выпусков, живого пригодного нет — маркировка погашена.
    `also` — прочие слоты чужой линии."""
    who = f" {link}" if link is not None else ""
    tail = (f" Резервный {', '.join(also)} тоже на выпуске другой линии.") if also else ""
    return f"🔴 Шлюз{who} — на выпуске другой линии, трафик через него не идёт.{tail}\n" + effect_line()


def gw_up(link: str | None) -> str:
    who = f" {link}" if link is not None else ""
    return f"🟢 Шлюз{who} снова в строю"


def switched(prev_link: str | None, new_link: str, new_name: str, prev_name: str | None, card: str,
             no_path: bool) -> str:
    """Трафик переключён на `new`; `prev` не назван — «прежний»; `card` — «в карточке
    шлюза» ссылкой на карточку нового."""
    head = (f"🔁 Шлюз переключён: {prev_link if prev_link is not None else 'прежний'} не отвечает, "
            f"трафик идёт через {new_link}.\n\n"
            "Исходящий адрес у пользователей сменился — российские приложения могут "
            f"попросить войти заново. Останусь на {new_name} и после того, как "
            f"{prev_name if prev_name is not None else 'прежний'} оживёт; вернуть трафик "
            f"обратно можно {card}.")
    if no_path:
        head += "\n\nТуннель до него жив — проверь аплинк и NAT на самом шлюзе"
    return head


def switch_refused(link: str, mins: int, card: str) -> str:
    return (f"🔴 {link} перестал отвечать через {mins} мин после "
            "переключения на него. Второе переключение подряд не делаю: проблема выглядит "
            "системной. " + effect_line()
            + f"\n\nПереключить принудительно можно {card}")


def standby_down(link: str, mins: int, active_name: str | None) -> str:
    via = f"трафик идёт через {active_name}" if active_name is not None else "трафик не затронут"
    return (f"⚠️ Резервный шлюз {link} не отвечает уже {mins} мин — "
            f"резерва сейчас нет. Пользователи не затронуты: {via}")


def standby_up(link: str, active_name: str | None) -> str:
    via = f". Трафик идёт через {active_name}" if active_name is not None else ""
    return f"🟢 Резервный шлюз {link} снова отвечает — остаётся в резерве{via}"


# ── шаблоны: шлюзы РФ-доступа ────────────────────────────────────────────────

def _link(value: Any) -> str:
    slot, name = entity(value)
    return gw_link(name, slot)


def _name(value: Any) -> str:
    """Имя шлюза; без имени — «Шлюз N», как у ссылки на него (`gw_link`)."""
    slot, name = entity(value)
    return esc(name or (f"Шлюз {slot}" if slot else ""))


def _card(value: Any) -> str:
    return ref("slot", entity(value)[0], CARD)


def _maybe(s: Shown, field: str) -> Any:
    value = s.get(field)
    return value if isinstance(value, dict) else None


def _named(value: Any) -> str | None:
    """Активный шлюз ссылкой; слота нет (номер 0 — обвязка без строки слота) или имени нет (слот снят) — шлюз не
    назван."""
    slot, name = entity(value)
    return gw_link(name, slot) if slot and name else None


@template(ev.evt_regionalRouting_unavailable, variants=["gateway_down"])
def _down(s: Shown) -> str:
    return gw_down(_named(s.get("slot")), also=[_link(g) for g in items(s, "also")])


@template(ev.evt_regionalRouting_unavailable, variants=["no_path"])
def _no_path(s: Shown) -> str:
    return gw_no_path(_named(s.get("slot")), also=[_link(g) for g in items(s, "also")])


@template(ev.evt_regionalRouting_unavailable, variants=["line"])
def _line(s: Shown) -> str:
    return gw_line(_named(s.get("slot")), also=[_link(g) for g in items(s, "also")])


@template(ev.evt_regionalRouting_unavailable, variants=["switch_refused"])
def _refused(s: Shown) -> str:
    minutes = s.get("minutes")
    return switch_refused(_link(s.get("slot")), int(minutes) if isinstance(minutes, int) else 1, _card(s.get("slot")))


@template(ev.evt_regionalRouting_restored, variants=["gateway_up"])
def _up(s: Shown) -> str:
    return gw_up(_named(s.get("slot")))


@template(ev.evt_regionalRouting_gateway_switched)
def _switched(s: Shown) -> str:
    prev, new = _maybe(s, "from"), s.get("to")
    return switched(_link(prev) if prev is not None else None, _link(new), _name(new),
                    _name(prev) if prev is not None else None, _card(new), text(s, "reason") == PROBE_NO_PATH)


@template(ev.evt_regionalRouting_standby_down)
def _standby_down(s: Shown) -> str:
    window = s.get("window")
    active = _maybe(s, "active")
    return standby_down(_link(s.get("slot")), max(1, int(window) // 60 if isinstance(window, int) else 0),
                        _name(active) if active is not None else None)


@template(ev.evt_regionalRouting_standby_up)
def _standby_up(s: Shown) -> str:
    active = _maybe(s, "active")
    return standby_up(_link(s.get("slot")), _name(active) if active is not None else None)


# ── шаблоны: обвязка и источники списков ─────────────────────────────────────

@template(ev.evt_regionalRouting_apply_failed)
def _apply_failed(s: Shown) -> str:
    line = os_line(s)
    return INFRA_BAD.format(what=INFRA_OPS.get(text(s, "op"), INFRA_ANY), err=f"{line}\n" if line else "")


@template(ev.evt_regionalRouting_apply_restored)
def _apply_restored(s: Shown) -> str:
    return INFRA_OK


def _count(s: Shown) -> str:
    value = s.get("count")
    return str(value) if isinstance(value, int) else "?"


def _err(s: Shown) -> str:
    """Текст системы отдельной строкой и пустая строка за ней; текста нет — абзаца нет."""
    line = os_line(s)
    return line + "\n\n" if line else ""


# исход правит сообщение хода «🚀 Развернуть» (`live`), у прочих администраторов — уведомлением. Удача записала линк
# обвязки, и он действует сразу (`Engine.awake`): перезапуска бота удача не просит
PROVISIONED: Final = "✅ <b>РФ-доступ развёрнут на сервере</b>"
PROVISIONED_NEXT: Final = f"Подключи шлюз в «{ref('gateways', 0, '🛰 Шлюзы')}»"
PROVISION_FAILED: Final = "⚠️ <b>РФ-доступ не развёрнут</b>"
PROVISION_TAIL: Final = "Наполовину ничего не осталось: следующий запуск начнёт с того же места"
PROVISION_APT: Final = "Частая причина — нет пакета dnsmasq-base в репозиториях образа"


@template(ev.evt_regionalRouting_provision, variants=["done"])
def _provisioned(s: Shown) -> str:
    return f"{PROVISIONED}\n{PROVISIONED_NEXT}"


@template(ev.evt_regionalRouting_provision, variants=["failed"])
def _provision_failed(s: Shown) -> str:
    codes = " · ".join(f"<code>{_e(v)}</code>" for v in (text(s, "reason"), text(s, "step"), text(s, "cause")) if v)
    lines = [PROVISION_FAILED, ""]
    if codes:
        lines.append(codes)
    line = os_line(s)
    if line:
        lines.append(line)
    if text(s, "reason") == "script":
        # совет о пакете — только при отказе шага установки пакета: у прочих шагов он уводит в сторону
        lines += ["", PROVISION_TAIL + (". " + PROVISION_APT if text(s, "step") == "apt" else "")]
    return "\n".join(lines).rstrip("\n")


@template(ev.evt_regionalRouting_lists_source_restored)
def _src_ok(s: Shown) -> str:
    return SRC_OK.format(url=_e(text(s, "url")), n=_count(s))


@template(ev.evt_regionalRouting_lists_update_failed, variants=["down"])
def _src_down(s: Shown) -> str:
    return SRC_DOWN.format(url=_e(text(s, "url")), err=_err(s), tries=s.get("tries", "?"))


@template(ev.evt_regionalRouting_lists_update_failed, variants=["gone"])
def _src_gone(s: Shown) -> str:
    return SRC_GONE.format(url=_e(text(s, "url")), err=_err(s), tries=s.get("tries", "?"))


@template(ev.evt_regionalRouting_lists_update_failed, variants=["empty"])
def _src_stale(s: Shown) -> str:
    return SRC_STALE.format(url=_e(text(s, "url")), n=_count(s))


# ── шаблоны: доступ выдан и отозван ──────────────────────────────────────────

def _donor(s: Shown) -> str:
    """Владелец устройств — ссылкой на человека (имя его Telegram-аккаунта из `owner`, пока нет —
    профильное)."""
    ident, name = entity(s.get("profile"))
    return ref("profile_tg", ident, esc_q(entity(s.get("owner"))[1] or name or "профиль"))


@template(ev.evt_regionalRouting_access_granted, roles=["user"])
def _granted(s: Shown) -> str:
    return _access.GRANTED_NOTICE


@template(ev.evt_regionalRouting_access_granted, roles=["holder"])
def _granted_holder(s: Shown) -> str:
    return _access.granted_holder(_donor(s))


@template(ev.evt_regionalRouting_access_revoked, roles=["user"])
def _revoked(s: Shown) -> str:
    return _access.REVOKED_NOTICE


@template(ev.evt_regionalRouting_access_revoked, roles=["holder"])
def _revoked_holder(s: Shown) -> str:
    return _access.revoked_holder(_donor(s))
