# S1: sandbox the probe's tree child (design, not built)

**Status:** designed by an Opus pass on 2026-12-08. Not built. It needs Joe's call, because it changes process tokens and file security labels on this machine.

**The gap:** the code the worker writes runs in the probe's tree child, and in the gate pytest, with full filesystem rights. So it can read the holdout file. It can also tell a holdout run from a scored one.

Today only a tripwire stands in the way: `forbid_added` rejects the word `holdout` in added code.

---

## Recommendation

Run the tree child and the gates as a **low-integrity copy of our own token**. Then give the holdout folder and every probe output folder a **"no read up" label**, `S:(ML;OICI;NRNWNX;;;ME)`.

- No admin rights are needed.
- No new dependencies: ctypes, in the parent only.
- An **audit hook** in the child serves as a reporting tripwire. A denied `open` reports `SANDBOX_DENY` on stderr, and the parent turns it into a guard failure, even when the candidate swallows the exception.

---

## Options ruled out

- **An audit hook alone.** The tree's own import already loads `ctypes`, `_winapi`, `socket` and `subprocess`. `os.stat` raises no audit event at all. Native code can skip the hook entirely.
- **A restricted token.** Python lives under the user profile, which only the user SID can read.
- **AppContainer.** Stronger, but it needs ACL grants on Python, the user site and the tree: about 250 lines, and fragile.
- **Copying the tree.** The child can still read the holdout by its absolute path.

---

## What it closes

- The child and the gates can no longer read the labelled folders. The OS enforces this, so native code cannot get around it either.
- They cannot write anything at Medium integrity: no `.pth` file in user site-packages, no state that carries over to the next attempt.
- Holdout and scored runs look the same to the child:
  - the same argv and a scrubbed env;
  - random output folder names;
  - stderr through a pipe instead of a file;
  - the hook blocks `_winapi.OpenProcess`, which would read the parent's command line.

## What it does not close

1. **A bypass of the hook through native code** reopens three things:
   - loopback network;
   - writes to low-writable places;
   - reading the parent's command line.

   The loop's fence would snapshot the low-writable places (`LocalLow`, `%TEMP%\Low`, `HKCU\Software\AppDataLow`) before and after each step.
2. **Task content.** A candidate that changes behaviour only on the 14 known prompts acts like the base on the holdout. A regression-only holdout cannot catch that, whatever the sandbox.
3. **Medium processes are untouched:** the loop, the probe parent and the worker. The worker's own confinement (M3) still matters.

---

## Sketch, about 430 lines

| Piece | Lines | What it does |
|---|---|---|
| `lowbox.py` | ~150 | Labels a folder (`SetNamedSecurityInfoW`). Makes a low-integrity token (`DuplicateTokenEx`, then `SetTokenInformation(TokenIntegrityLevel)`). A `Popen` that launches with `CreateProcessAsUserW`. A `run()` for the gates. A `selftest` that checks a low child cannot read a path. |
| `probe_loop.py` | ~70 | TreeClient uses `lowbox.Popen`, a scrubbed env and a stderr pipe, and collects violations. The child installs the hook before `import synapse`. Random output folder names. Violations join the guard list. |
| `loop.py` | ~60 | At setup: label the holdout folder and the output folders, then refuse the run if a low child can still read the holdout. Run the gates through `lowbox.run` with redirected TEMP and USERPROFILE. Snapshot the low-writable places in the fence. |
| tests | ~150 | Label and deny. A stub tree that reads the holdout fails selfcheck and scores the failure value. The hook blocks a set of calls. The base tree still passes selfcheck. A gate can neither read the holdout nor write a `.pth`. Both run modes look identical. |

**Verified by running it on this machine (CPython 3.12.10):**

- **The low-integrity child:** a low-integrity spawn works from this session's token, the folder label works, and a read is denied by the label.
- **The audit-event table:** which calls raise an audit event and which do not.
- **What the base tree imports.**

**Guessed, not yet tested:**

- whether `ctypes.call_function` fires for every foreign call;
- whether the `Popen` override fits subprocess internals;
- whether gate pytest still passes with TEMP and USERPROFILE redirected.
