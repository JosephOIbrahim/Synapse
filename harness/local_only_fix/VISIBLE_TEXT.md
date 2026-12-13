# What an artist reads from this branch

Every line this branch can put in front of an artist, quoted exactly, with
where it is built and where it is shown. Line numbers are at the WORDING
commit that adds this file.

`<host>` is the service's host name, for example `api.anthropic.com`.

---

## The Local only refusal

**Built:** `python/synapse/model_access.py:607` (`local_only_refusal`)

> Local only is on, so SYNAPSE did not contact <host>.

When the project rules cannot be read, Local only counts as on and the
same function builds (`model_access.py:606`, reason text from `:565`):

> Project model rules could not be read. Open Project rules to review them. SYNAPSE did not contact <host>.

**Shown, GUARD group:**

- **Connect models > Check**, cloud service: the status line shows the
  refusal instead of "Paste an API key to check this service."
  `python/synapse/panel/connection_dialog.py:298`
- **TypeSafe > Save session key**: the key field is cleared and the key
  status line shows the refusal for `api.typesafe.ai`.
  `connection_dialog.py:403`
- **TypeSafe status line**: `connection_dialog.py:449`

  > Unavailable: Local only is on, so SYNAPSE did not contact api.typesafe.ai.

- **Chat, on send** to a cloud engine whose key was withheld: the worker
  shows the provider's `key_error_message()`, which bind sets to the
  refusal. `python/synapse/panel/claude_worker.py:569` (set at
  `python/synapse/panel/connections.py`, `bind_provider`).

**Shown, earlier commits on this branch (same text, other surfaces):**

- **Model list** in Connect models, cloud address: the list's stop reason.
  `python/synapse/panel/model_discovery.py:121` (set), `:62-63` (shown).
  The refusal reaches it as `MetadataError(..., "local_only")`; FIX-006
  adds that stop to `metadata_probes.request_json` (`:33-35`).
- **Chat, clicking a web link**: `python/synapse/panel/chat_display.py:495-497`.
- **World Labs Atlas** requests and downloads: `python/synapse/worldlabs/client.py:142`
  (`_local_only_stop`, raised at `:161` and `:248`).

**Shown, WORDING group:**

- **Engine chip tooltip**, Local only on, cloud engine selected
  (`python/synapse/panel/synapse_panel.py:4899`, tooltip built at `:4900`
  and the `setToolTip` after it):

  > Engine & model - click to switch
  >
  > <connection detail>
  > Local only is on, so SYNAPSE did not contact <host>.

  Before: the last line read `No key for <engine>`.

---

## The forgotten-keys line (WORDING group)

**Built:** `python/synapse/model_access.py:176` (`KEYS_FORGOTTEN_NOTICE`)

> Keys you typed for services off this computer, including the TypeSafe key, were forgotten. Paste them again after turning Local only off.

**Shown only when** the save that turned Local only on made SYNAPSE forget
at least one key:

- **Chat**, after the Local only switch: `synapse_panel.py:2563`, right
  after the existing "Local only is on. ..." line.
- **Project rules > Save** with Local only chosen: a message box titled
  "Project rules". `python/synapse/panel/project_rules.py:161`

**Known gaps, for ruling.**

1. The sentence says "including the TypeSafe key" whenever any key was
   forgotten, even when no TypeSafe key was held.
2. The count includes a bound provider holding a key read from the
   environment, not typed. With a cloud engine selected and only
   `ANTHROPIC_API_KEY` set, the line still says "Keys you typed ... Paste
   them again", which is wrong for that artist.

Both come from one count that does not say which kinds of key were dropped.
A fix is a per-kind count from `drop_remote_keys`; not done here.

---

## Not artist-facing

- `headless turn: Local only is on, so SYNAPSE did not contact <host>.`
  `claude_worker.py:1786`. Bench harness only (`run_turn_blocking`),
  commit b50d9597, for ruling.
- `ProbeResult` rows with `reason="local_only"` from the provider probes
  (`python/synapse/panel/providers/probe.py:610`). Whether a surface shows
  them was not traced here.
