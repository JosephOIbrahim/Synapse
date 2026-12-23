"""Ask the local model every case in every arm, and write down what it called.

    python harness/choosing/run.py --base-url http://127.0.0.1:8080/v1 --model NAME --out results.jsonl
    python harness/choosing/run.py --dry-run          every request is built, none is sent
    python harness/choosing/run.py --estimate         how long a run takes

No tool is run and Houdini is not needed. The same command again carries on
where a stopped run left off. score.py reads the result file.

A reply may look before it acts. Up to LOOK_ROUNDS replies of read-only calls
are answered from scenes.json; the next reply has to act or answer. Three,
because the longest sensible look for one of these jobs is the scene, one node
and one name lookup. A fourth means the model is not getting to the job.
"""
from __future__ import annotations

import argparse
import http.client
import json
import random
import socket
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import choosing_common as common  # noqa: E402
import choosing_wire as wire  # noqa: E402

LOOK_ROUNDS = 3
ORDER_SEED = 5106
#: Cases asked in one arm before the next arm's turn. The arms take turns so
#: that a slow spell hits all of them; in blocks, because each arm has its own
#: prompt and the server reads it again at every switch, which the panel never
#: makes it do. The first call of a block is marked cold.
BLOCK = 10
#: Used by --estimate until a results file can say. Reading is what the seat's
#: server log showed on 2026-12-09 (history_view.py: about 4,000 tokens for each
#: of 106 cache misses in 344 s). Writing speed and reply length are guesses.
READ_TOKENS_PER_S, WRITE_TOKENS_PER_S, REPLY_TOKENS, REPLIES_PER_CASE = 1200, 35, 120, 1.6
STOP_AFTER_ERRORS = 3


class ServerRefused(Exception):
    """The server answered, but not with a reply."""


def plan(cases, arms, block=BLOCK):
    """(arm, case, cold) in the order asked."""
    cases = sorted(cases, key=lambda c: c["id"])
    random.Random(ORDER_SEED).shuffle(cases)
    out = []
    for number, start in enumerate(range(0, len(cases), block)):
        turn = number % len(arms)
        for arm in arms[turn:] + arms[:turn]:
            out += [(arm, case, i == 0) for i, case in enumerate(cases[start:start + block])]
    return out


class _Copy:
    """Hands the reply to the panel's parser and keeps the raw call arguments,
    which the parser drops when they are not JSON."""

    def __init__(self, response):
        self.response, self.data = response, b""

    def read(self, size):
        chunk = self.response.read1(size)
        self.data += chunk
        return chunk

    def arguments(self):
        parts = {}
        for line in self.data.decode("utf-8", "replace").splitlines():
            if not line.startswith("data:"):
                continue
            try:
                choices = json.loads(line[5:]).get("choices") or []
            except (ValueError, AttributeError):
                continue
            for choice in choices:
                for call in (choice.get("delta") or {}).get("tool_calls") or []:
                    index = call.get("index", 0)
                    parts[index] = parts.get(index, "") + ((call.get("function") or {}).get("arguments") or "")
        return [parts[i] for i in sorted(parts)]


def ask(provider, body, timeout, key=None):
    """One request. ``timeout`` is the whole call, not each read."""
    scheme, host, path = provider._get_endpoint()
    kind = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
    conn, late = kind(host, timeout=timeout), threading.Event()
    sock = None      # kept: a reply that closes the connection takes conn.sock with it

    def cut():
        late.set()
        try:
            (sock or conn.sock).shutdown(socket.SHUT_RDWR)
        except (OSError, AttributeError):
            pass
    timer = threading.Timer(timeout, cut)
    started = time.monotonic()
    provider.last_usage = provider.last_timings = None
    provider.last_cut = {}
    try:
        timer.start()
        headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
        if key:
            headers["Authorization"] = "Bearer " + key
        conn.request("POST", path, body=json.dumps(body).encode("utf-8"), headers=headers)
        sock = conn.sock
        response = conn.getresponse()
        if response.status != 200:
            detail = response.read(400).decode("utf-8", "replace")
            raise ServerRefused("HTTP %d: %s" % (response.status, " ".join(detail.split())[:200]))
        copy = _Copy(response)
        provider._stream_complete = False
        stop, blocks = provider._parse_sse_stream(copy, lambda _text: None, late.is_set)
        if late.is_set():
            raise TimeoutError
        if not provider._stream_complete:
            raise ServerRefused("the reply stopped before its end")
    except TimeoutError:
        raise
    except Exception as exc:
        if late.is_set():
            raise TimeoutError from exc
        raise
    finally:
        timer.cancel()
        conn.close()
    calls, raw = [], copy.arguments()
    for i, block in enumerate(b for b in blocks if b["type"] == "tool_use"):
        call = {"id": block["id"], "name": block["name"], "input": block["input"]}
        problem = provider.last_cut.get(block["id"])
        if problem:
            call.update(bad=problem["reason"], raw=(raw[i] if i < len(raw) else "")[:2000])
        calls.append(call)
    text = " ".join(b["text"] for b in blocks if b["type"] == "text").strip()
    return {"secs": round(time.monotonic() - started, 2), "text": text, "calls": calls, "stop": stop,
            "usage": provider.last_usage, "timings": provider.last_timings,
            "model": getattr(provider, "reported_model", None)}, blocks


def run_case(builder, case, arm, timeout, key=None):
    """Ask until the model makes a call that would change the scene, answers in
    words, or has looked LOOK_ROUNDS times."""
    talk, replies, sizes, end = builder.conversation(case, arm), [], [], None
    while end is None:
        body = talk.body()
        sizes.append(talk.size(body))
        started = time.monotonic()
        try:
            reply, blocks = ask(builder.provider, body, timeout, key)
        except TimeoutError:
            replies.append({"secs": round(time.monotonic() - started, 2), "calls": [], "text": ""})
            end = "timeout"
            break
        for call in reply["calls"]:
            call["kind"] = talk.kind(call)
        replies.append(reply)
        kinds = [c["kind"] for c in reply["calls"]]
        first = next((k for k in kinds if k in ("scene", "malformed")), None)
        if first:
            end = "call" if first == "scene" else "malformed"
        elif not kinds:
            end = "text" if reply["text"] else "empty"
        elif len(replies) > LOOK_ROUNDS:
            end = "only_looked"
        else:
            talk.answer(blocks, reply["calls"])
    return {"arm": arm, "case": case["id"], "end": end, "replies": replies, "sizes": sizes,
            "secs": round(sum(r["secs"] for r in replies), 2)}


def header(builder, cases_file, a, arms) -> dict:
    """What must be the same for two parts of one result file."""
    return {"type": "run", "split": a.split, "cases_sha256": common.sha(common.HERE / cases_file),
            "frozen": common.file_hashes(), "recipe_code_sha256": common.recipe_code_hash(),
            "arms": {arm: builder.arm_facts(arm) for arm in arms}, "model": a.model, "base_url": a.base_url,
            "sampling": dict(builder.sampling, max_tokens=wire.MAX_TOKENS), "window": wire.WINDOW,
            "look_rounds": LOOK_ROUNDS, "timeout_s": a.timeout, "block": BLOCK, "order_seed": ORDER_SEED,
            "limit": a.limit}


def resume(path, head):
    """The (arm, case) pairs already asked. A last line cut short is removed."""
    if not path.exists() or not path.stat().st_size:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(head) + "\n", encoding="utf-8", newline="\n")
        return set()
    lines, rows = path.read_text(encoding="utf-8").splitlines(), []
    for i, line in enumerate(lines):
        try:
            rows.append(json.loads(line))
        except ValueError:
            if i != len(lines) - 1:
                raise SystemExit("%s: line %d is not readable" % (path, i + 1)) from None
    if not rows:
        raise SystemExit("%s holds no run. Delete it or give another --out." % path)
    changed = [k for k in head if rows[0].get(k) != head[k]]
    if changed:
        raise SystemExit("%s was made with different settings (%s). Use another --out."
                         % (path, ", ".join(changed)))
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8", newline="\n")
    return {(r["arm"], r["case"]) for r in rows[1:] if r["end"] != "error"}


def dry_run(builder, cases, arms) -> int:
    over, largest = 0, {}
    for arm in arms:
        for case in cases:
            talk = builder.conversation(case, arm)
            size = talk.size(talk.body())
            largest[arm] = max(largest.get(arm, size), size, key=lambda s: s["estimated_tokens"])
            over += not size["fits"]
    print("Built %d requests (%d cases, %d arms). None was sent." % (len(cases) * len(arms), len(cases), len(arms)))
    for arm in arms:
        facts, size = builder.arm_facts(arm), largest[arm]
        print("  %-9s %2d tools, %d characters of prompt and tools (%+d), largest first request about %d tokens"
              % (arm, facts["tools"], facts["fixed_chars"], facts["added_chars"], size["estimated_tokens"]))
    print("With a %d-token reply, %s the %d-token window."
          % (wire.MAX_TOKENS, "%d do NOT fit" % over if over else "all fit", wire.WINDOW))
    print("Token figures are estimates from characters. A run records the server's own count.")
    return 1 if over else 0


def estimate(builder, cases, arms, out) -> int:
    asked = len(cases) * len(arms)
    rows = [r for r in common.read_jsonl(out)[1:] if r["end"] != "error"] if out and Path(out).exists() else []
    if rows:
        each = sum(r["secs"] for r in rows) / len(rows)
        print("%d of %d done, %.1f s each on this PC." % (len(rows), asked, each))
        print("About %d minutes left." % max(0, round((asked - len(rows)) * each / 60)))
        return 0
    cold = sum(1 for _, _, first in plan(cases, arms) if first)
    prompt = max(builder.arm_facts(arm)["fixed_chars"] for arm in arms) / wire.FIXED_CHARS_PER_TOKEN
    replies = asked * REPLIES_PER_CASE
    secs = cold * prompt / READ_TOKENS_PER_S + replies * (REPLY_TOKENS / WRITE_TOKENS_PER_S + 400 / READ_TOKENS_PER_S)
    print("%d cases x %d arms = %d questions, about %d replies." % (len(cases), len(arms), asked, replies))
    print("About %d minutes, if the model writes %d tokens a second and %d a reply. Those two are guesses: a model "
          "that thinks first takes several times longer." % (round(secs / 60), WRITE_TOKENS_PER_S, REPLY_TOKENS))
    print("For a figure from this PC, let a run do a few minutes, stop it, and use --estimate --out FILE.")
    return 0


def check_endpoint(builder, a) -> dict:
    """What a local server says about itself. Refuses one with a smaller window."""
    facts = {"window": builder.provider.context_window(), "sampling": builder.provider.server_sampling()}
    if facts["window"] and facts["window"] < wire.WINDOW:
        raise SystemExit("The server runs a %d-token window. This test needs %d, the window the panel's short "
                         "roster is for." % (facts["window"], wire.WINDOW))
    if not facts["window"]:
        print("The server does not report its window. Check that it runs %d tokens." % wire.WINDOW, file=sys.stderr)
    return facts


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--base-url", help="the OpenAI-compatible address, such as http://127.0.0.1:8080/v1")
    ap.add_argument("--model", help="the model name the server knows")
    ap.add_argument("--out", help="result file (.jsonl); an existing one is carried on")
    ap.add_argument("--split", default="scored", choices=("scored", "dev"))
    ap.add_argument("--arms", default=",".join(common.ARMS), help="default: %(default)s")
    ap.add_argument("--timeout", type=float, default=120.0, help="seconds for one reply (default %(default)s)")
    ap.add_argument("--limit", type=int, help="only the first N cases, to try the setup; never scored")
    ap.add_argument("--allow-remote", action="store_true", help="let --base-url be another machine")
    ap.add_argument("--key-env", help="environment variable that holds the server's key, if it needs one")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--estimate", action="store_true")
    a = ap.parse_args(argv)
    arms = [x.strip() for x in a.arms.split(",") if x.strip()]
    if not arms or len(set(arms)) != len(arms) or not set(arms) <= set(common.ARMS):
        ap.error("--arms takes any of: " + ", ".join(common.ARMS))
    cases_file = "cases_%s.jsonl" % a.split
    cases = [c for _, c, _ in plan(common.load_cases(a.split), ["x"])]
    if a.limit is not None:
        cases = cases[:a.limit]
    if a.dry_run or a.estimate:
        builder = wire.Builder()
        return dry_run(builder, cases, arms) if a.dry_run else estimate(builder, cases, arms, a.out)

    if not (a.base_url and a.model and a.out):
        ap.error("a run needs --base-url, --model and --out")
    if a.timeout <= 0:
        ap.error("--timeout must be more than 0")
    if urlsplit(a.base_url).scheme not in ("http", "https"):
        ap.error("--base-url must start with http:// or https://")
    common.use_repo()
    from synapse.panel.connections import is_loopback
    try:
        local = is_loopback(a.base_url)
    except ValueError as exc:
        ap.error("--base-url: %s" % exc)
    if not local and not a.allow_remote:
        ap.error("%s is not this PC. The test is for the local model; --allow-remote overrides." % a.base_url)
    if a.split == "scored" and common.frozen_problems():
        raise SystemExit("Not run: " + "; ".join(common.frozen_problems()))
    key = None
    if a.key_env:
        import os
        key = os.environ.get(a.key_env)
        if not key:
            ap.error("%s is not set" % a.key_env)

    builder = wire.Builder(a.base_url, a.model)
    server = check_endpoint(builder, a)
    head, path = header(builder, cases_file, a, arms), Path(a.out)
    head["server"] = server
    done = resume(path, head)
    todo = [(arm, case, cold) for arm, case, cold in plan(cases, arms) if (arm, case["id"]) not in done]
    print("%d to ask, %d done already." % (len(todo), len(done)), file=sys.stderr)
    errors, last_arm = 0, None
    with path.open("a", encoding="utf-8", newline="\n") as out:
        for number, (arm, case, _cold) in enumerate(todo, 1):
            try:
                row = run_case(builder, case, arm, a.timeout, key)
                errors = 0
            except (OSError, http.client.HTTPException, ServerRefused) as exc:
                row = {"arm": arm, "case": case["id"], "end": "error", "error": repr(exc)[:300],
                       "replies": [], "sizes": [], "secs": 0}
                errors += 1
            except Exception as exc:  # a model error event, or a reply the parser cannot read
                from synapse.model_access import ModelRequestFailed
                if not isinstance(exc, ModelRequestFailed):
                    raise
                row = {"arm": arm, "case": case["id"], "end": "error", "error": repr(exc)[:300],
                       "replies": [], "sizes": [], "secs": 0}
                errors += 1
            row["cold"] = arm != last_arm
            last_arm = arm
            out.write(json.dumps(row) + "\n")
            out.flush()
            last = row["replies"][-1]["calls"] if row["replies"] else []
            print("%d/%d %s %s %s %s %.1fs" % (number, len(todo), arm, case["id"], row["end"],
                                               ",".join(c["name"] for c in last), row["secs"]),
                  file=sys.stderr, flush=True)
            if errors >= STOP_AFTER_ERRORS:
                print("Stopped: %d errors in a row. The last: %s. Fix the server and run the same command again."
                      % (errors, row["error"]), file=sys.stderr)
                return 3
    print("Done. Score it: python harness/choosing/score.py %s" % a.out, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
