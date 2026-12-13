# Key still in memory in Local Only, sends refused

Written at commit 1bc4c549; updated for the guard commits after it. Line numbers in files those commits changed (`claude_worker.py`, `worldlabs/client.py`, `connection_dialog.py`, `connections.py`) are approximate: re-check with grep before citing. The same list is in the `drop_remote_keys` docstring (`python/synapse/panel/connections.py`).

These are the places that can still hold an API key while Local only is on. In each one, the send is refused before any request is built. The headless turn and `AtlasClient` changes (b50d9597, dc38b9b9) are a separate ruling.

**What every path below ends at.** `model_access.require_access` raises "Local only is active. This model cannot receive project content." for a service off this machine (`python/synapse/model_access.py:646`).

---

## Holds a key; the send is refused

**Worker frame variable, panel turn**

- **Holds:** `python/synapse/panel/claude_worker.py:567`, `api_key = self._provider.resolve_key()` in `ClaudeWorker.run()`.
  - For a provider the panel bound while Local only was on, this is now `None` (`bind_provider` withholds the key, `connections.py:398`).
  - It is the key only when the turn started before the switch.
- **Guard:** `guarded_stream` calls `require_access` before every provider stream, at `model_access.py:892` and again at `:905`.
- **Test:** `tests/test_local_only_keys.py::test_stream_with_a_held_key_builds_no_request_and_leaves_no_trace`.
- **Test:** `tests/test_local_only_key_canary.py`, the `on-*` cases (replays `_conversation_loop(CANARY)`).

**Worker frame variable, headless turn**

- **Holds:** `claude_worker.py:1779`, `api_key = worker._provider.resolve_key()` in `run_turn_blocking` (bench harness).
  - The provider there is unbound, so this reads the configured key.
- **Guard:** the same `guarded_stream`, `model_access.py:892` and `:905`.
- **Commits b50d9597 + dc38b9b9 + 26f5e9b7 (for ruling):** under Local only the turn raises `headless turn: Local only is on, so SYNAPSE did not contact <host>.` before the read. An engine whose address cannot be read logs a warning and fails closed: the address counts as off this machine, so Local only refuses (`... did not contact that address.`). With Local only off nothing changes, so the bench fake still runs.
- **Test:** `tests/test_local_only_headless_atlas.py` (refusal without a key read; forced address error logs and refuses; both controls with Local only off). `tests/test_no_progress_stop.py` covers the bench fake.

**Router SDK client**

- **Holds:** `python/synapse/routing/router.py:121` (`RouterConfig.llm_api_key`) and `:1029-1036` (`_get_llm_client`: reads `llm_api_key`, then `make_anthropic_client(api_key=...)`).
  - Nothing in `python/synapse` sets `llm_api_key`; only an outside caller can.
- **Guard:** the sends at `router.py:705` and `:939` go through `guarded_create`. That calls `begin_attempt` at `model_access.py:749`, which calls `require_access` at `:667`.
- **Test:** the existing `tests/test_model_transports.py::test_sdk_denial_then_approval_then_revocation`.

**Daemon SDK client**

- **Holds:** `python/synapse/host/daemon.py:241` (`self._resolved_api_key = self._resolve_api_key()` at start) and `:532` (`make_anthropic_client(api_key=self._resolved_api_key)`).
- **Guard:** the send at `python/synapse/cognitive/agent_loop.py:293` goes through `guarded_create`, then `model_access.py:749` and `:667`.
- **Test:** the existing SDK denial test above.
- **Not dropped:** `_sdk_state` pins the key digest the client was built with.

**`AtlasClient.__init__`**

- **Holds:** `python/synapse/worldlabs/client.py:152`, `resolve_key(api_key, saved=...)` at construction.
- **Guard:** `_request` calls `_local_only_stop(API_ORIGIN)` at `client.py:159`, before the key is checked or sent. Downloads stop at `:246`. The stop itself is at `:142`.
- **Test:** the existing Atlas cases in `tests/test_local_only_guards.py`.
- **Commit b50d9597 (for ruling):** `__init__` reads no key under Local only (`key_source` "none").
- **Test:** `tests/test_local_only_headless_atlas.py::test_atlas_client_reads_no_key_under_local_only`, with a Local only off control.

**`configured_providers()` probe**

- **Holds:** `python/synapse/panel/providers/probe.py:1001`, `bool(prov.resolve_key())` for each probe engine. The key is read to say whether one is set, then dropped with the frame.
- **Guard:** no request is built here.
- **Test:** none.

**`ConnectionDialog` key copy**

- **Holds:** the typed key field while the modal is open.
- **Now (FIX-003):** `self._keys = cn.SessionKeys(session_keys or {})` in `__init__`, so switching Local only on while the dialog is open drops its remote entries. `_candidate` uses `cn.key_for(provider)`, so no configured key is read for a withheld service. `_check` shows the Local only refusal instead of "Paste an API key". `_save_jev_key` keeps no TypeSafe key under Local only; `_refresh_jev_status` reads no key.
- **Guard:** `check_connection` stops through `_local_only_stop` (`connections.py`), before any request. A chosen key goes through `bind_provider`, which withholds it.
- **Test:** `tests/test_local_only_dialog_keys.py` (methods compiled from source, no Qt).

**TypeSafe key in the environment**

- **Holds:** `python/synapse/jev/credentials.py`, `_configured_key()` reads `TYPESAFE_API_KEY` on every `resolve_key()`. The session key is dropped on the switch; the environment value is the artist's.
- **Guard:** `python/synapse/jev/adapter.py:279` (`judge`) and `python/synapse/jev/selection_suggestions.py:64` (`_permission`) stop before the key is read.
- **Test:** `test_jev_judge_reads_no_key_under_local_only`, `test_jev_suggestion_permission_reads_no_key_under_local_only`.

**`os.environ`**

- **Holds:** every provider key variable, set by the artist.
- **Guard:** none is needed. No code path under Local only reads it for a service off this machine (the paths above), except `configured_providers()` (no request). An environment key stays in the environment and is read again once Local only is off (pinned in `tests/test_local_only_wording.py`).

---

## Listed on request: no longer holds a key under Local only

**Panel `__init__`**

- **Was:** `python/synapse/panel/synapse_panel.py:816`, `self._session_keys = SessionKeys()`. It holds typed keys for the panel's lifetime.
- **Now:** switching Local only on removes every entry for a service off this machine (`drop_remote_keys`, `connections.py:343`, called from `save_policy`). A key typed while Local only is on is withheld at bind (`connections.py:398`).
- **Test:** `test_switching_local_only_on_drops_typed_session_keys`; `tests/test_local_only_panel_keys.py::test_panel_typed_keys_are_dropped_when_local_only_turns_on` (evaluates the real `__init__` assignment).

**`_route_connection`**

- **Was:** `synapse_panel.py:2727`, `key = cn.key_for(provider, self._session_keys)`.
- **Now:** `key_for` returns `None` without reading for a service off this machine (`connections.py:376`, check at `:382`).
- **Test:** none for the call site. `key_for` itself is covered by `test_key_for_reads_neither_typed_nor_configured_key_under_local_only`.

**Bound providers**

- **Now:** `provider._panel_session_key` is `None` under Local only (`connections.py:399`). Turning Local only on clears it (`drop_remote_keys`).
- **Test:** `test_switching_local_only_on_drops_a_bound_providers_cloud_key`.

---

## Call sites with no test of their own

Each keeps its guard; every send is still refused before a request is built.

- `configured_providers()`, `providers/probe.py:1001`: reads keys, builds no request.
- `_route_connection`, `synapse_panel.py:2733`: `key_for` returns None without a read (tested on its own); sends pass `guarded_stream` / `require_access`.
- The FIX-005 setter, `synapse_panel.py:1544`: only the chip render is tested; no key is read or sent either way.

---

## Out of reach of any in-process check

- Frames and tracebacks of calls that already returned.
- Key bytes left in freed Python string memory or in ssl and socket C buffers. Python never zeroes them.
- Houdini's `hou.secure` store.
