"""legacy.py — следы выпусков до 4.2.0 в состоянии живых баз: код 4.2.0 их не пишет и не читает.

Перечень закрыт и снят с живых хостов (tests5/fixtures/live_state_keys.txt); по сходству имени он не расширяется: прочее
незнакомое — причина не начинать перенос.
"""
from __future__ import annotations

from typing import Final, Mapping

from . import Role

_S: Final[frozenset[Role]] = frozenset({"server"})
_G: Final[frozenset[Role]] = frozenset({"gateway"})

LEGACY: Final[Mapping[str, frozenset[Role]]] = {
    "admin_reissue_announced": _S, "container_started_at": _S,
    "gw_bundle_deps_<N>": _S, "gw_bundle_deps_notified_<N>": _S, "gw_bundle_issued_at_<N>": _S,
    "gw_bundle_ssh_allow_<N>": _S, "gw_bundle_ssh_allow_notified_<N>": _S, "gwlink_svc_at_<N>": _S,
    "lan_peers_announced": _S, "lan_space_announced": _S, "pause_balance_migrated": _S, "rf_acct_since": _S,
    "routing_link_down_streak": _S, "rt_link_avail": _S, "rt_src_bad:<fp>": _S,
    "gw_mark_status": _G, "gwlink_applied_pending": _G,
    "update_wait": _S | _G, "update_waiting": _S | _G,
}
