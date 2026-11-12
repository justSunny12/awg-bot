"""_plan.py — проверки команды обновления и ступень, фиксация и откат набора.

Сервер называет только тег; агент проверяет сам: сборка из выпуска, не ниже
COMPAT_FLOOR, выпуск есть на GitHub и не за барьером пропущенных, digest
ассета совпал с названным сервером, то же поколение AmneziaWG; ступень вверх —
тем же выбором цели роли с условием `needs_main` по версии сервера из `role`,
вниз — сразу на цель.
"""
from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING, Any

from awgbot.agent.gw._kit import Rec
from awgbot.agent.gw.upd._cmd import TAG_RE, upd_cmd, upd_save, upd_state, v

if TYPE_CHECKING:
    from awgbot.agent.gw.upd.ops import Upd


def upd_plan(u: "Upd", target: str = "", digest: str | None = None) -> tuple[Any, str, str]:
    """(ступень, исход, причина): исход «step» — ставить ступень; «done» —
    уже на цели; «refused» / «failed» — с причиной. Ходит на GitHub.
    target/digest — не из команды (понижение при откате набора)."""
    from awgbot.common.compat import COMPAT_FLOOR, below_floor
    h = u.p.host
    cmd = upd_cmd(u)
    target = target or str(cmd.get("target") or "")
    inst = h.parse_version(h.installed())
    want = h.parse_version(target)
    if inst is None or want is None:
        return None, "refused", "версия не читается"
    if below_floor(target):
        return None, "refused", f"{v(target)} ниже версии совместимости {v(COMPAT_FLOOR)}"
    if want == inst:
        return None, "done", ""
    try:
        releases = h.list_releases()
    except h.update_error as e:
        return None, "failed", f"GitHub не ответил: {e}"
    if not h.is_release_build(inst, releases):
        return None, "refused", f"агент — сборка не из выпуска ({v(h.installed())})"
    rel = next((r for r in releases if r.version == want), None)
    if rel is None:
        return None, "refused", f"выпуска {v(target)} нет на GitHub"
    if not rel.usable():
        return None, "refused", f"метаданные {rel.tag} не прочитаны"
    barrier = next((r for r in releases if inst < r.version < want and not r.usable()), None)
    if barrier is not None and want > inst:
        return None, "refused", f"{rel.tag} за пропущенным выпуском {barrier.tag}"
    sent = str(cmd.get("digest") or "") if digest is None else digest
    if sent and (not rel.sha256 or sent != f"sha256:{rel.sha256}"):
        return None, "refused", f"digest {rel.tag} у GitHub не совпал с названным сервером AWG"
    gen, have = rel.awg_generation(), h.awg_generation()
    if gen and have and gen != have:
        return None, "refused", f"{rel.tag} несёт AmneziaWG поколения {gen}, у шлюза — {have}"
    if want < inst:
        return rel, "step", ""                        # понижение — сразу на цель
    # цель снята (сервер на ней) — шлюзу она годится; прочие снятые ступенями не станут
    capped = [dataclasses.replace(r, withdrawn="", prerelease=False) if r.version == want else r  # type: ignore[type-var]
              for r in releases if r.version <= want]
    peer = u.p.svc.update_gate(u.p.svc.server_version())
    step = h.pick_target(inst, capped, peer)
    if step is None:
        if h.pick_target(inst, capped) is not None:
            return None, "refused", f"{rel.tag} нужен сервер AWG новее (сейчас {v(u.p.svc.server_version())})"
        return None, "refused", f"ступени до {rel.tag} для шлюза нет"
    return step, "step", ""


def upd_commit(u: "Upd", msg: Rec) -> bool:
    """`upd_commit`: набор зафиксирован — удержанное прежнее прочь."""
    cmd = upd_cmd(u)
    if str(msg.get("id") or "") != cmd.get("id"):
        return False
    cmd["committed"] = True
    upd_save(u, cmd)
    u.p.host.commit()                                 # `awg-bot __update_commit` — запускает служба хоста
    return True


def upd_revert(u: "Upd", msg: Rec) -> str:
    """`upd_revert {to}`: прежнее в удержании — «local» (откат на месте, без
    сети); нет — «remote» (понижение с GitHub на to, проверки заново);
    «bad» — чужая команда или цель не читается."""
    h = u.p.host
    cmd = upd_cmd(u)
    to = str(msg.get("to") or "")
    if str(msg.get("id") or "") != cmd.get("id") or not TAG_RE.match(to):
        return "bad"
    if cmd.get("state") in ("reverting", "reverted", "revert_failed") and cmd.get("revert_to") == v(to):
        return "same"                                 # повтор той же команды отката — второго не запускать
    if h.parse_version(to) == h.parse_version(h.installed()):
        upd_save(u, {**cmd, "revert_to": v(to)})
        upd_state(u, "reverted")
        return "done"
    local = h.revert_check() == 0
    upd_save(u, {**cmd, "state": "reverting", "revert_to": v(to), "revert_local": local,
                 "target": cmd.get("target"), "step": ""})
    if local:
        h.revert()                                    # `awg-bot __update_revert` — запускает служба хоста
        return "local"
    return "remote"
