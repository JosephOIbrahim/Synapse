# What an artist reads from this branch

Every line this branch can put in front of an artist, quoted exactly, with
where it is built and where it is shown. Line numbers are at the commit
that last changed this file. Re-check them with grep before citing.

`<host>` is the service's host name, for example `api.anthropic.com`.

---

## The Local only refusal

**Built:** `python/synapse/model_access.py:627` (`local_only_refusal`)

> Local only is on, so SYNAPSE did not contact <host>.

When the project rules cannot be read, Local only counts as on. The same
function then builds this line (`model_access.py:626`, with the reason
text from `:585`):

> Project model rules could not be read. Open Project rules to review them. SYNAPSE did not contact <host>.

**Shown, GUARD group:**

- **Connect models > Check** on a cloud service. The status line shows the
  refusal instead of "Paste an API key to check this service."
  `python/synapse/panel/connection_dialog.py:298`
- **TypeSafe > Save session key.** The key field is cleared and the key
  status line shows the refusal for `api.typesafe.ai`.
  `connection_dialog.py:403`
- **TypeSafe status line:** `connection_dialog.py:449`

  > Unavailable: Local only is on, so SYNAPSE did not contact api.typesafe.ai.

- **Chat, on send** to a cloud engine whose key was withheld. The worker
  shows the provider's `key_error_message()`, which bind sets to the
  refusal. `python/synapse/panel/claude_worker.py:569`; it is set in
  `python/synapse/panel/connections.py`, `bind_provider`.

**Shown, earlier commits on this branch (same text, other surfaces):**

- **Model list** in Connect models, for a cloud address: the list's stop
  reason. Set at `python/synapse/panel/model_discovery.py:121`, shown at
  `:63`. The refusal arrives as `MetadataError(..., "local_only")`, from
  `providers/metadata_probes.py:33` (FIX-006).
- **Chat, clicking a web link:** `python/synapse/panel/chat_display.py:495`.
- **World Labs Atlas** requests and downloads:
  `python/synapse/worldlabs/client.py:142` (`_local_only_stop`, called at
  `:161` and `:248`).

**Shown, WORDING group:**

- **Engine chip tooltip**, with Local only on and a cloud engine selected.
  The reason is chosen at `synapse_panel.py:4900` and the tooltip is built
  from `:4901`:

  > Engine & model - click to switch
  >
  > <connection detail>
  > Local only is on, so SYNAPSE did not contact <host>.

  Before this change, the last line read `No key for <engine>`.

---

## The forgotten-keys line (WORDING group)

**Built:** `python/synapse/model_access.py:177` (`forgotten_keys_notice`).

It is built from the per-kind count that `drop_remote_keys` returns
(`connections.DroppedKeys`: `typed`, `typesafe`, `configured`). It says
only what happened.

**Typed or pasted keys only** (`:190`):

> Keys you typed for services off this computer were forgotten; paste them again after turning Local only off.

**Typed keys and the TypeSafe key** (`:187`):

> Keys you typed for services off this computer, including the TypeSafe key, were forgotten; paste them again after turning Local only off.

**TypeSafe key only** (`:193`):

> The TypeSafe key you typed was forgotten; paste it again after turning Local only off.

**A key from outside SYNAPSE**, such as the environment, .env or Houdini's
key store (`:195`). On its own:

> Keys set outside SYNAPSE, such as in your environment, are kept, and SYNAPSE does not send them to services off this computer while Local only is on.

(Was "are kept and are not used while Local only is on" until 2026-12-13: broader than the truth, since an environment key for a service on this computer is used, and the daemon reads ANTHROPIC_API_KEY at boot. Support review N6.)

When typed keys were dropped too, this sentence follows the typed-key
sentence after one space.

It is true from the code:
- Only the bound engine's copy is dropped (`_panel_session_key = None`).
  The variable stays in `os.environ`.
- After Local only is off, the next connection builds a fresh engine
  (`_make_provider`, `synapse_panel.py:2411`), and `key_for` reads the
  variable again.
- Pinned by `tests/test_local_only_wording.py::test_an_environment_key_is_kept_and_used_again_once_local_only_is_off`.

**Nothing held:** no line.

**Shown:**

- **Chat**, after the Local only switch, right after the existing
  "Local only is on. ..." line: `synapse_panel.py:2562`.
- **Project rules > Save** with Local only chosen: a message box titled
  "Project rules". `python/synapse/panel/project_rules.py:160`.

**How a key is classed.** A bound engine's key counts as "from outside
SYNAPSE" only when `key_for` read it from configuration: it sets
`provider._panel_key_configured`. Every other key counts as typed. That
includes a key pasted into Connect models and checked, which is bound
without going through `key_for`. Each copy counts, so the numbers are not
shown; they only decide which sentences apply.

**Known gap (timing, not false text).** An engine from a connection that
was released can stay alive until garbage collection. If it is still
alive at the switch, its key copy is counted and the "kept" sentence can
appear, or not, depending on when collection runs. Every sentence shown
is still true.

---

## Not artist-facing

- `headless turn: Local only is on, so SYNAPSE did not contact <host>.`
  Raised at `claude_worker.py:1789`. This is the bench harness only
  (`run_turn_blocking`, commits b50d9597 and dc38b9b9, for ruling).
- When the engine's address cannot be read, the line ends `did not contact that address.`:
  it fails closed, with a warning logged.
- `ProbeResult` rows with `reason="local_only"` from the provider probes
  (`python/synapse/panel/providers/probe.py:613`). Whether any surface
  shows them was not traced.

---

## Call sites with no test of their own

Each one keeps its guard. In every case the send is still refused before
any request is built.

- **`configured_providers()`**, `providers/probe.py:1001`, reads each key to
  say whether one is set. It builds no request.
- **`_route_connection`**, `synapse_panel.py:2733`, calls
  `cn.key_for(provider, self._session_keys)`. `key_for` returns None
  without a read under Local only (tested on its own), and every send
  passes `guarded_stream` / `require_access`.
- **The FIX-005 setter**, `synapse_panel.py:1544`
  (`self._engine_withheld = getattr(connection, "key_withheld", None)`).
  Only the chip render line is tested. If the setter were lost, the chip
  would go back to "No key for <engine>"; no key is read or sent either way.

The headless entry and `AtlasClient.__init__` are now tested
(`tests/test_local_only_headless_atlas.py`).
