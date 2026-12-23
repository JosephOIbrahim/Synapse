# Install SYNAPSE

[Back to README](../../README.md) · [First session](quickstart.md)

**Validation targets for 5.105.9** are Windows x64 with Houdini 22.0.508 and 22.0.429, using bundled Python 3.13. Houdini 22.0.400 is retired; its last tested version is 5.105.8.
Houdini runs SYNAPSE with its own Python.

## Windows installer

**[Windows Setup v5.105.9](https://github.com/JosephOIbrahim/Synapse/releases/download/v5.105.9/SYNAPSE-5.105.9-Setup.exe)**
packages the v5.105.9 source and the pinned Moneta 1.3.0 Python backend. It
includes the panel as of v5.105.9 with `/spatial`, the Render footer row and
the scene-reading Scatter recipe.

**Setup creates the local key.** When `~/.synapse/auth.key` holds no readable key
line, Setup writes one before the configuration changes; a file that holds a
readable key line is left alone, and any other `auth.key` is replaced. In the default local mode SYNAPSE listens on this machine only (127.0.0.1). Restart
Claude Code and any other MCP client after installing so they read the key.
Setup includes a pinned native Rust artifact. Fresh supported Windows x64 / H22.0.508 / Python 3.13.17 setups receive ON only after actual isolated native execution and encrypted-mirror reopen checks. Explicit OFF and existing default-OFF registrations remain OFF. An existing ON setup must pass qualification; unsupported ON or failed checks refuse activation.

**Already using native Rust or custom package settings?** Read the
[existing-setup instructions](../../INSTRUCTIONS.md#existing-native-on-or-off-setups).
Supported custom environment entries and extra paths are retained. Edited managed
packages, multiple registrations, conditional settings and custom Houdini paths
stop automatic migration. Earlier tags and downloads are preserved.

[Release notes and validation limits](../releases/v5.105.9.md) · [SHA-256 checksums](https://github.com/JosephOIbrahim/Synapse/releases/download/v5.105.9/SHA256SUMS.txt)

For a published version, first compare the installer with the SHA-256 in
that same release's `SHA256SUMS.txt`. Stop if you cannot verify it.

1. Save your scene and close Houdini.
2. Open Setup. This installer is unsigned, so Windows may show an unknown publisher.
3. Select the Houdini application and the preference folder used by your launcher.
4. Install into the suggested application folder, or another dedicated folder.
5. Start Houdini. The first time, the Synapse panel opens by itself; after that, use the
   **Synapse** shelf tab or **New Pane Tab → Synapse**. Then run **Doctor**.
   Continue with [Connect a model](#3-connect-a-model).

Setup includes required Python dependencies and the separately licensed Moneta
bundle; it needs no terminal, Git or system Python. Model credentials and optional
external services are separate.

**Read the downloaded installer's own validation record.** The
[5.105.9 verification asset](https://github.com/JosephOIbrahim/Synapse/releases/download/v5.105.9/installer-verification.json)
covers that installer only. Extraction and isolated execution of its embedded
maintenance engine are distinct from the interactive Windows wizard,
registry/shortcut integration and clean-machine qualification. Setup refuses
direct downgrades. To go back to 5.105.8, uninstall 5.105.9, then install the
verified 5.105.8 package. See the [release limits](../releases/v5.105.9.md#limits).

The source installation steps below are an alternative route. Avoid running
the source scripts over a registration managed by the Setup wizard.

## Source installation

Source scripts do not install or automatically enable the optional native Rust artifact.
They create no auth key either: put one line of random text in `~/.synapse/auth.key`
to turn authentication on.

Use a terminal with Python available for these scripts. Installing a system
Python does not replace Houdini's own runtime.

### 1. Keep a copy of the repository

Check out the
[v5.105.9 tag](https://github.com/JosephOIbrahim/Synapse/tree/v5.105.9) into a
permanent folder. Open a terminal in
the folder containing `install.py`.

If you use Git instead:

```shell
git clone --branch v5.105.9 https://github.com/JosephOIbrahim/Synapse.git
cd Synapse
```

### 2. Run both installers

```shell
python scripts/install_synapse_package.py
python install.py
```

The first registers the package and its source paths. The second installs panel,
shelf and icon files. Restart Houdini after both finish.

<details>
<summary><strong>OneDrive, custom preferences, or multiple Houdini versions?</strong></summary>

Give both installers the **same actual Houdini preference folder**. The panel
installer does not automatically discover every OneDrive/custom location.

Replace this example path before running:

```shell
python scripts/install_synapse_package.py --pref-dir "C:/Users/you/OneDrive/Documents/houdini22.0"
python install.py --houdini-prefs "C:/Users/you/OneDrive/Documents/houdini22.0"
```

Both support `--dry-run` to preview writes. Keep the source repository in place;
the package refers to that location.

</details>

## 3. Connect a model

Open the Synapse panel (it opens by itself on the first launch), then **Connect models**
below the prompt.

1. Choose the engine and model.
2. Enter an API key if the service needs one. For Ollama, start the local service first.
3. Set **Task needs** to **Build and edit networks** for node creation.
4. Click **Check connection**, then **Use this model** when the check succeeds.

The check requests model metadata; it does not send your scene or prompt.
Keys entered here stay in the panel session and are cleared when the panel closes.
An in-flight response may finish after closing. Existing environment keys are
also supported.

**Connect models** selects the AI service. The separate **Connect** button starts
the local Houdini bridge. Use **Doctor** for model-free diagnostics.

[Continue to your first build →](quickstart.md)

## Verify the installation

For Setup installations, choose **Verify SYNAPSE installation** from the Windows
Start menu, then use **Doctor** inside Houdini for live diagnostics.

For source installations, run from the repository folder:

```shell
python scripts/install_synapse_package.py --verify
python install.py --verify
```

For a custom folder, include the same `--pref-dir` or `--houdini-prefs` option you
used during installation. These verification commands do not write files.

The package verifier reports `PASS`, `FAIL` and `MANUAL`. A `MANUAL` row needs
a check inside Houdini; it is not a completed test.

An unset `ANTHROPIC_API_KEY` is a `MANUAL` row, not a failure. That key is
needed only for Claude models. An Ollama-only setup, another provider, or a key
entered only in the panel has nothing to put there: use **Check connection** in the
panel, and read **Doctor** for the running setup.

## Updating

For Setup installations, save and close Houdini, then run a newer reviewed Setup
in the same application folder. To uninstall, use Windows **Installed apps →
SYNAPSE → Uninstall**. Setup preserves projects, memory, credentials, preferences
and user-added files.

For source installations, download the new release or update your clean Git
checkout, rerun both scripts, and restart Houdini. Read the
[upgrade guide](../studio/UPGRADE.md) for build changes.

Stage 0 saved suggestions match the exact SYNAPSE version. Existing records are
retained, but need a matching rehearsal and import before they qualify for a new
version. The ordinary panel works without this optional suggestion setup.

## For contributors

Use a separate environment for stock-Python development. Match the current
[CI configuration](../../.github/workflows/ci.yml):

```shell
python -m pip install -e ".[dev,websocket,mcp]"
python -m pytest tests/ -m "not needs_houdini" -q -rs
```

Use `python -m pytest tests/ -q -rs` for the unfiltered suite. Missing runtimes and
optional substrates report explicit skips; there is no fixed test-count promise.
Native Python/Qt/USD checks are separate from a live Houdini session.

The shipped SDK wheels target Windows Python 3.11/3.13. Other interpreter/OS
combinations use installed dependencies and require their own native qualification.
See [the two test environments](../CI_TWO_WORLDS.md).

Windows Setup includes pinned Moneta 1.3.0. Source installs need a separately
available Moneta checkout for that backend. Optional Hanish and Octavius setup
is separate from the basic install:
[LOOP configuration](../MEMORY_LOOP_REPAIR.md) and
[Stage 0 experience setup](../development/rsi_stage0.md).
