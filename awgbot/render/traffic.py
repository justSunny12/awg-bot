"""traffic.py — тексты событий трафика: лимит исчерпан, близко к лимиту,
добавка трафика, месячный сброс.

Слова те же, что у прежних функций текста (`domain/notices/traffic`,
`domain/services/traffic/bonus`): там они теперь берутся отсюда. «До какого
числа приостановлен» — 1-е следующего месяца, год — только не как у момента
события; объём добавки и скобка о её расчёте — по настройке добавки, которую
событие несёт полями.
"""
from __future__ import annotations

import math
from typing import cast

from awgbot.proto import events as ev
from awgbot.render import moment
from awgbot.render.events import Shown, template
from awgbot.render.units import _BYTES_PER_GB, amount
from awgbot.render.words import at_of, esc, items, link, name_of, num, text, when

# ── объёмы ───────────────────────────────────────────────────────────────────

def gb_limit(num_bytes: int) -> str:
    """Лимит в целых ГБ для уведомлений: «500 ГБ». 0 = безлимит (в перечислениях
    такие не показываем, но на всякий)."""
    return f"{int(round(num_bytes / _BYTES_PER_GB))} ГБ"


def gb_text(num_bytes: int) -> str:
    """«10 ГБ», «0,5 ГБ», «0,25 ГБ» — до сотых, без хвостовых нулей."""
    gb = round(num_bytes / _BYTES_PER_GB, 2)
    s = f"{gb:.2f}".rstrip("0").rstrip(".")
    return s.replace(".", ",") + " ГБ"


def bonus_note(kind: str, pct: int, cap: int, given: int, limit_bytes: int) -> str:
    """Скобка в уведомлении админу: у процентов — откуда число («10% лимита»);
    упёрлись в потолок — и он: у «N%» — «10% лимита, не более половины», у
    «N% M» — «10% лимита, не более 50 ГБ»; у «ГБ» — пусто."""
    if kind == "pct":
        # упёрлись в половину лимита (маленький лимит, округление вверх) — так и сказать
        halved = given >= limit_bytes // 2 and math.ceil(limit_bytes * pct / 100 / _BYTES_PER_GB) * _BYTES_PER_GB > given
        return f"{pct}% лимита, не более половины" if halved else f"{pct}% лимита"
    if kind == "pct_cap":
        capped = given >= cap * _BYTES_PER_GB and limit_bytes * pct / 100 > given
        return f"{pct}% лимита, не более {cap} ГБ" if capped else f"{pct}% лимита"
    return ""


# ── месячный сброс ───────────────────────────────────────────────────────────

def reset_client_text(total_limit: int, device_lines: list[str]) -> str:
    """Профилю: сброс и доступный объём профиля; устройства не перечисляются
    (device_lines решает только, слать ли уведомление). total_limit>0 — строка
    объёма."""
    parts = ["Начался новый месяц — лимиты трафика обнулены 🙂"]
    if total_limit > 0:
        parts.append(f"Доступно на текущий месяц: {gb_limit(total_limit)}")
    return "\n".join(parts)


def reset_friend_text(device_lines: list[str]) -> str:
    """Гостю: сброс и ЕГО лимитные устройства списком « · имя — объём» (с вылетом)."""
    return ("Начался новый месяц — лимиты трафика обнулены 🙂\n"
            "Доступно на текущий месяц:\n" + "\n".join(f" · {ln}" for ln in device_lines))


def reset_line(device_name: str, limit: int) -> str:
    """Строка устройства в уведомлении о сбросе: «имя — 50 ГБ»."""
    return f"{esc(device_name)} — {gb_limit(limit)}"


# ── потребление ──────────────────────────────────────────────────────────────
# link — имя устройства ссылкой на его карточку, name — имя профиля ссылкой
# (готовая разметка)

def dev_warn_text(link_: str, pct: int) -> str:
    return f"⚠️ Устройство {link_}: израсходовано ~{pct}% месячного лимита"


def dev_over_text(link_: str, until: str) -> str:
    return (f"🔴 Устройство {link_}: месячный лимит исчерпан. "
            f"Доступ приостановлен до {until} или пока лимит не увеличат")


def friend_dev_over_host_text(link_: str, until: str) -> str:
    return (f"🔴 Устройство {link_} (передано другу): лимит исчерпан, "
            f"доступ приостановлен до {until}")


def cli_warn_text(pct: int) -> str:
    return f"⚠️ Израсходовано ~{pct}% месячного лимита профиля (суммарный на все устройства)"


def cli_bonus_text(amount: str, until: str) -> str:
    """amount — «10 ГБ» / «0,5 ГБ» (gb_text)."""
    return (f"📈 Месячный лимит исчерпан. Добавлено {amount} до конца месяца — "
            f"разово, больше в этом месяце квота не вырастет. Лимит сбросится {until}")


def cli_bonus_admin_text(name: str, amount: str, note: str = "") -> str:
    """note — откуда число у процентного бонуса («10% лимита»), пусто — без скобок."""
    tail = f" ({note})" if note else ""
    return f"📈 Профиль {name}: лимит исчерпан — выдано {amount}{tail} до конца месяца"


def cli_limit_off_text(until: str) -> str:
    """Бонус выключен (0): лимит исчерпан — доступ сразу приостановлен."""
    return f"🔴 Месячный лимит исчерпан. Доступ всех устройств приостановлен до {until}"


def cli_limit_off_admin_text(name: str) -> str:
    return f"🔴 Профиль {name}: лимит исчерпан — доступ приостановлен"


def cli_over_text(until: str) -> str:
    return f"🔴 Дополнительная квота исчерпана. Доступ всех устройств приостановлен до {until}"


def cli_over_admin_text(name: str) -> str:
    return f"🔴 Профиль {name}: исчерпан лимит и доп. квота — доступ приостановлен"


def admin_self_over_text() -> str:
    return "🔴 Твой месячный лимит исчерпан (уведомление, доступ не тронут)"


def admin_dev_over_text(link_: str) -> str:
    return f"🔴 Устройство {link_}: месячный лимит исчерпан (уведомление, доступ не тронут)"


# ── шаблоны ──────────────────────────────────────────────────────────────────

def _dev(s: Shown) -> str:
    """Имя устройства «в ёлочках» ссылкой на его карточку."""
    device = s.fields["device"]
    return link("device", device, esc(f"«{name_of(device)}»"))


def _profile(s: Shown) -> str:
    return link("profile", s.fields["profile"], esc(name_of(s.fields["profile"])))


def _until(s: Shown) -> str:
    """1-е следующего месяца: «01.10», в другом году — «01.01.27»."""
    return moment.fmt_date_ui(when(s, "until"), s.tz, at_of(s))


def traffic_limit_changed_notice(old_b: int, new_b: int) -> str:
    """«Лимит трафика изменён: ∞ → 100 ГБ в месяц»."""
    def _f(b: int) -> str:
        return amount(b, _BYTES_PER_GB) if b else "∞"
    tail = " ГБ в месяц" if new_b else " в месяц"
    return f"Лимит трафика изменён: {_f(old_b)} → {_f(new_b)}{tail}"



@template(ev.evt_traffic_quota_exceeded, variants=["admin_device"], roles=["admin"])
def _admin_device(s: Shown) -> str:
    return admin_dev_over_text(_dev(s))


@template(ev.evt_traffic_quota_exceeded, variants=["admin_profile"], roles=["admin"])
def _admin_profile(s: Shown) -> str:
    return admin_self_over_text()


@template(ev.evt_traffic_quota_exceeded, variants=["device", "profile", "profile_no_bonus"], roles=["holder"])
def _over_holder(s: Shown) -> str:
    return dev_over_text(_dev(s), _until(s))


@template(ev.evt_traffic_quota_exceeded, variants=["device"], roles=["user"])
def _device_over(s: Shown) -> str:
    return dev_over_text(_dev(s), _until(s))


@template(ev.evt_traffic_quota_exceeded, variants=["handed_device"], roles=["user"])
def _handed_over(s: Shown) -> str:
    return friend_dev_over_host_text(_dev(s), _until(s))


@template(ev.evt_traffic_quota_exceeded, variants=["profile"], roles=["user"])
def _profile_over(s: Shown) -> str:
    return cli_over_text(_until(s))


@template(ev.evt_traffic_quota_exceeded, variants=["profile"], roles=["admin"])
def _profile_over_admin(s: Shown) -> str:
    return cli_over_admin_text(_profile(s))


@template(ev.evt_traffic_quota_exceeded, variants=["profile_no_bonus"], roles=["user"])
def _limit_off(s: Shown) -> str:
    return cli_limit_off_text(_until(s))


@template(ev.evt_traffic_quota_exceeded, variants=["profile_no_bonus"], roles=["admin"])
def _limit_off_admin(s: Shown) -> str:
    return cli_limit_off_admin_text(_profile(s))


@template(ev.evt_traffic_quota_warning, variants=["device"])
def _device_warn(s: Shown) -> str:
    return dev_warn_text(_dev(s), num(s, "percent"))


@template(ev.evt_traffic_quota_warning, variants=["profile"], roles=["user"])
def _profile_warn(s: Shown) -> str:
    return cli_warn_text(num(s, "percent"))


@template(ev.evt_traffic_bonus_granted, roles=["user"])
def _bonus(s: Shown) -> str:
    return cli_bonus_text(gb_text(num(s, "amount")), _until(s))


@template(ev.evt_traffic_bonus_granted, roles=["admin"])
def _bonus_admin(s: Shown) -> str:
    note = bonus_note(text(s, "bonus_kind"), num(s, "bonus_pct"), num(s, "bonus_cap"), num(s, "amount"),
                      num(s, "limit"))
    return cli_bonus_admin_text(_profile(s), gb_text(num(s, "amount")), note)


def _lines(s: Shown) -> list[str]:
    limits = items(s, "device_limits")
    return [reset_line(name_of(d), int(cast(int, limits[i])) if i < len(limits) else 0)
            for i, d in enumerate(items(s, "devices"))]


@template(ev.evt_traffic_month_reset, roles=["user"])
def _reset(s: Shown) -> str:
    return reset_client_text(num(s, "limit"), _lines(s))


@template(ev.evt_traffic_month_reset, roles=["holder"])
def _reset_holder(s: Shown) -> str:
    return reset_friend_text(_lines(s))


@template(ev.evt_traffic_limit_changed)
def _traffic_limit(s: Shown) -> str:
    return traffic_limit_changed_notice(num(s, "before"), num(s, "after"))
