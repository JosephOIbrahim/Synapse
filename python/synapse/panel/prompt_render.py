"""Renders by prompt: prepare, start, cancel, progress.

It drives the Render window's own model and requests, with the window closed or open, so
both show the same render. Two yeses: one to prepare, one to start. The second is bound to
the prepared plan (its request id and digest) and nothing else can use it.
"""
from __future__ import annotations

import logging
import ntpath
from datetime import datetime

try:
    from PySide6 import QtCore
except ImportError:  # pragma: no cover
    from PySide2 import QtCore

from synapse.panel.render_presenter import DEFAULT_FORM, NOT_REACHED, POLL_STATES, SHOW_THE_SETTINGS, ended_report, expected_frames, frame_text, job_presentation, kind_text, prepared_summary, progress_text, start_values, too_many_frames
from synapse.prompts.conversation import Question

logger = logging.getLogger(__name__)

WAIT = "The last render request is still being answered. Try again in a moment."
NONE = "I don't see a render that is running or prepared."
ONLY_PREPARED = "Nothing is rendering. A render was prepared but never started. It stays in the Render window, under Recent renders."
ALSO_PREPARED = "Prepared but not started: %s. It's in the Render window, under Recent renders."
NOT_STARTED = "Not started yet: %s.\n\nType \u201cstart the render\u201d when you want it."
NOT_SAVED = ("The scene has changes that aren't saved, and a render uses the saved file. Type \u201csave the scene\u201d first, "
             "then ask for the render again.")
_ENDED = {"complete", "incomplete", "failed", "cancelled"}
NO_CONNECTION = ("SYNAPSE isn't connected to Houdini, so the saved renders can't be read. A render that is under way goes on by itself. "
                 "Press Connect at the top of the panel, then ask again.")
UNKNOWN = ("The render was not prepared. The scene's own %s can't be read: it has no render settings, or its stage has not cooked yet. "
           "Say it in the request, for example \u201crender frames 1-20 at 1280x720, 64 samples\u201d, or " + SHOW_THE_SETTINGS + " and ask again.")
NOT_KNOWN_YET = "The scene's own %s can't be read right now. Type %s before you say yes, or " + SHOW_THE_SETTINGS + ". Nothing is prepared with a guess."
_ONE_OF_THE_RANGE = ("current", "first", "middle", "last")
_LIMITS = ("purpose", "time_limit_minutes", "disk_limit_gb")


def _made(job) -> str:
    """When the service took this render in. It stays the same, and a later one is greater."""
    return str(job.get("created_at") or job.get("updated_at") or "")


def _changed(job) -> str:
    return str(job.get("updated_at") or "")


def _named(job) -> str:
    """"shot.hiplc, frames 1-3, PREVIEW, prepared 2026-12-27 15:04", so that one render is told from another."""
    plan = job.get("plan") if isinstance(job.get("plan"), dict) else {}
    frames, when = expected_frames(job) or (), _prepared_at(job)
    return ", ".join(part for part in (
        ntpath.basename(str(plan.get("source_hip") or "Render")),
        "frame%s %s" % ("s" if len(frames) > 1 else "", frame_text(frames)) if frames else "",
        "PREVIEW" if plan.get("purpose") == "preview" else "",
        "prepared %s" % when if when else "") if part)


def _prepared_at(job) -> str:
    """When the service made this render's copy of the scene, in this PC's time, or ""."""
    try:
        return datetime.fromisoformat(str(job["created_at"]).replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d %H:%M")
    except (KeyError, ValueError, OSError, OverflowError):
        return ""


class PromptedRender(QtCore.QObject):
    FIRST_MS, LONGEST_MS = 2000, 15000
    AGAIN_MS = 1500
    UNCONFIRMED_LOOKS = 8                               # about 50 seconds

    def __init__(self, panel):
        super().__init__(panel if isinstance(panel, QtCore.QObject) else None)
        self._panel, self._need, self._then, self._following = panel, set(), None, None
        self._no = set()                                # prepared renders that the artist said no to
        self._chat, self._asked_in = object(), {}       # the conversation on screen, and where each render was asked, by its id
        self._timer = QtCore.QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._look)

    # -- small parts --------------------------------------------------------------
    @property
    def _window(self):
        window = getattr(self._panel, "_render_workspace_dialog", None)
        if window is None:
            from synapse.panel.render_workspace import RenderWorkspaceDialog
            window = self._panel._render_workspace_dialog = RenderWorkspaceDialog(self._panel)
        if getattr(self, "_wired", None) is not window:
            window.responded.connect(self._responded)
            self._wired = window
        return window

    def _say(self, words):
        self._panel._chat.append_system_message(words)

    def _ask(self, question, plan):
        """A question that arrives by itself never lands under a line being typed, nor in another chat or
        scene than the request, nor while the model is answering: a yes there would start the render."""
        from synapse.panel import prompt_drive
        asked_here = self._asked_in.get((self._window._model.job or {}).get("request_id")) == self._here()
        worker = getattr(self._panel, "_worker", None)      # kept until its last words are on screen
        if not asked_here or worker is not None or prompt_drive.talk(self._panel).waiting is not None or self._panel._input.toPlainText().strip():
            self._say("%s\n\nType \u201cstart the render\u201d when you want it." % plan)
        else:
            prompt_drive.ask(self._panel, question, plan)

    def _here(self):
        """The conversation on screen and the scene file. Scenes in one folder share a conversation."""
        from synapse.panel import prompt_drive
        return self._chat, prompt_drive._hip()

    def chat_changed(self):
        """Another conversation is on screen now. What is still on its way is told there, not asked."""
        self._chat = object()

    def _unsent(self, what) -> bool:
        """The Render window refused before anything was sent, so no answer will come."""
        if self._then is None or self._need & self._window._inflight:
            return False
        self._then = None
        self._say("%s %s" % (what, self._window._model.observation_note or "Open the Render window to see why."))
        return True

    def _after(self, kinds, then):
        """Run ``then`` when every named request has been answered."""
        self._need, self._then = set(kinds), then

    def _responded(self, kind):
        self._need.discard(kind)
        if self._then is not None and not self._need:
            then, self._then = self._then, None
            then()

    def _state(self):
        model = self._window._model
        return job_presentation(model.job, observation_note=model.observation_note)

    # -- prepare --------------------------------------------------------------------
    def plan(self, values) -> str:
        form = dict(self._window._model.form)
        form.update(self._limits(values))
        now, notes, missing = start_values(self._scene_starts(), form, values)
        size = "at %dx%d" % (now["width"], now["height"]) if "width" in now else "at %s" % self._part_of_scene(values.get("resolution"))
        samples = "%d samples" % now["samples"] if "samples" in now else "the scene's own samples"
        frames = values.get("frames")
        lines = ["Prepare a render? %s %s, %s. %s This copies the saved scene and checks it. "
                 "Nothing renders until you say yes a second time." % (
                     "The scene's own frame range" if not frames else "The %s frame" % frames if frames in _ONE_OF_THE_RANGE
                     else "Frames %s" % frames, size, samples, kind_text(form).replace("\n", " "))]
        lines += notes
        too_many = too_many_frames(frames or self._scene_range())
        if too_many:
            lines.append(too_many + " Type them before you say yes.")
        if self._unsaved():
            lines.append(NOT_SAVED)
        if missing and self._in_houdini():
            lines.append(NOT_KNOWN_YET % (" and ".join(missing), " and ".join(
                {"size": "one, such as \u201c1280x720\u201d,", "number of samples": "a number, such as \u201c64 samples\u201d,"}[m] for m in missing)))
        if values.get("unused"):
            lines.append("Not used: %s. A render goes through the camera in the scene's render settings." % ", ".join(
                "\u201c%s\u201d" % word for word in values["unused"]))
        return "\n\n".join(lines)

    @staticmethod
    def _part_of_scene(asked) -> str:
        if not asked:
            return "the scene's own size"
        return "%d pixels wide" % asked[1] if asked[0] == "wide" else "%d percent of the scene's own size" % round(asked[1] * 100)

    @staticmethod
    def _in_houdini() -> bool:
        from synapse.panel import prompt_drive
        return prompt_drive._hou() is not None

    @staticmethod
    def _unsaved() -> bool:
        from synapse.panel import prompt_drive
        try:
            return prompt_drive._hou().hipFile.hasUnsavedChanges() is True
        except Exception:  # noqa: BLE001 -- the inspection reads it again after the yes
            logger.debug("whether the scene is saved was not read", exc_info=True)
            return False

    @staticmethod
    def _scene_range() -> str:
        """The scene's own frame range, or "" where Houdini can't say it now."""
        from synapse.panel import prompt_drive
        try:
            first, last = prompt_drive._hou().playbar.frameRange()
            return "%d-%d" % (first, last)
        except Exception:  # noqa: BLE001 -- the inspection reads it again after the yes
            logger.debug("the frame range was not read", exc_info=True)
            return ""

    @staticmethod
    def _scene_starts() -> dict:
        """The scene's own size and samples, where Houdini can say them now. The inspection reads them again."""
        from synapse.panel import prompt_drive
        hou = prompt_drive._hou()
        try:
            from synapse.server import farm_scene
            found = farm_scene.sources(hou) if hou is not None else []
            return farm_scene.starts_from(found[0]) if found else {}
        except Exception:  # noqa: BLE001 -- only the first question is less exact without it
            logger.debug("the scene's render settings were not read", exc_info=True)
            return {}

    def _which_frames(self, asked) -> str:
        """The frames to render, or "" when "the last frame" can't be worked out."""
        window = self._window
        if asked == "current":
            return "" if window._playhead is None else str(window._playhead)
        if asked in _ONE_OF_THE_RANGE:
            if len(window._inspected_range) != 3:
                return ""
            first, last, _step = window._inspected_range
            return str({"first": first, "last": last, "middle": (first + last) // 2}[asked])
        return asked or window._inspected_frames        # "the scene's own", not those of the render before

    def _connect(self) -> None:
        """After Houdini is opened again nobody has pressed Connect yet. A question about a render does it."""
        from synapse.panel import prompt_drive
        ensure = getattr(self._panel, "_ensure_bridge", None)
        if ensure is None or prompt_drive._hou() is None:
            return
        try:
            from synapse.server.hwebserver_adapter import is_running
        except ImportError:
            return
        if not is_running():
            ensure()

    @staticmethod
    def _limits(values):
        """A render is final, with the usual limits, unless this line says otherwise."""
        return {k: values.get(k) or DEFAULT_FORM[k] for k in _LIMITS}

    def prepare(self, values) -> bool:
        window = self._window
        if window._model.pending or self._then is not None or "inspect" in window._inflight:
            self._say(WAIT)                         # an inspection under way may be of the scene before
            return True
        self._connect()
        here = self._here()
        window._new_render() if window._model.job else None
        self._say("Checking the saved scene.")
        self._after(("capabilities", "inspect"), lambda: self._prepare(values, here))
        window._call("capabilities", "synapse_farm_capabilities", {})
        window._inspect(force=True)
        return True

    def _prepare(self, values, asked_in):
        window, model = self._window, self._window._model
        if self._here()[1] != asked_in[1]:
            self._say("The scene file changed, so the render was not prepared. Ask again in the scene to render.")
            return
        if model.job or model.pending:              # the button would start that one
            self._say("The Render window was used meanwhile, so this render was not prepared. Ask for it again.")
            return
        model.edit(self._limits(values))
        now, _notes, missing = start_values(window._starts.get(model.form["source_node"]), model.form, values)
        frames = self._which_frames(values.get("frames"))
        model.edit({**now, **({"frames": frames} if frames else {})})
        window._write_form()
        if window._unsaved or window._inspected_hip == "":
            self._say("The render was not prepared. %s" % (
                window._inspection_note or "Save the scene first, then ask again."))
            return
        if asked_in[1] and window._inspected_hip not in (None, asked_in[1]):       # it was open for a moment
            self._say("The scene file changed, so the render was not prepared. Ask again in the scene to render.")
            return
        if window._inspected_hip is None or model.form["source_hip"] != window._inspected_hip:
            self._say("The render was not prepared, because the open scene could not be read. Try again in a moment.")
            return

        if missing or not frames:
            self._say(UNKNOWN % " and ".join([*missing, *([] if frames else ["frame"])]))
            return
        too_many = too_many_frames(frames)
        if too_many:
            self._say("The render was not prepared. %s" % too_many)
            return

        def answered():
            job = model.job
            if job is None:                         # the service said no, and nothing was kept
                self._say(model.observation_note)
                return
            self._asked_in[job.get("request_id")] = asked_in
            if job.get("state") == "status_unavailable":
                self._say("The render service has not confirmed that this render was prepared. %s\n\n"
                          "Nothing renders until you say yes. SYNAPSE keeps checking and tells you when it is ready."
                          % (job.get("note") or ""))
            self._prepared()
        self._after(("prepare",), answered)
        window._primary_action()
        self._unsent("The render was not prepared.")

    def _prepared(self):
        ready = self.ready_question()
        if ready is not None:
            self._ask(*ready)
        elif self._window._model.job and self._window._model.job.get("state") in POLL_STATES:
            self._follow()
        else:
            self._tell()

    # -- start ------------------------------------------------------------------------
    def ready_question(self, asked=None):
        """``(question, plan)`` for the prepared render or the missing frames of an ended one, or None. The text
        and what a yes starts come from one record. With ``asked``, a waiting question's values: that question's
        own text, or None when the window holds another render by now."""
        window = getattr(self._panel, "_render_workspace_dialog", None)
        if window is None or not (asked or window._model.can_submit or window._model.can_continue):
            return None
        bound = self._bound(window._model)
        if asked and bound != dict(asked):
            return None
        return Question("render_start", bound), self.start_plan(bound)

    @staticmethod
    def _bound(model):
        """What a yes covers: this plan, and for missing frames this run of it."""
        job = model.job or {}
        bound = {"request_id": job.get("request_id"), "digest": job.get("digest")}
        return dict(bound, attempt=model.next_attempt) if job.get("state") == "incomplete" else bound

    def start_plan(self, bound=None) -> str:
        job = self._window._model.job or {}
        scene = ntpath.basename(str((job.get("plan") or {}).get("source_hip") or ""))
        lines = ["Scene: %s" % scene if scene else ""]
        if _prepared_at(job):
            lines.append("Prepared: %s, from the scene as it was saved then" % _prepared_at(job))
        if "attempt" in (bound or {}):
            left = len(job["plan"]["frames"]) - len(job.get("verified_frames") or [])
            ask = "Render the %s? The finished frames stay as they are." % (
                "missing frame" if left == 1 else "%d missing frames" % left)
        else:
            lines.append(prepared_summary(job))
            ask = "Start rendering?"
        return "%s\n\n%s" % ("\n".join(line for line in lines if line), ask)

    def start(self, values) -> bool:
        window, job = self._window, self._window._model.job or {}
        if window._model.pending or self._then is not None:
            self._say(WAIT)
            return True
        if (job.get("request_id"), job.get("digest")) != (values.get("request_id"), values.get("digest")):
            self._say("That render changed after you were asked, so it was not started. Ask for the render again.")
            return True
        if self._bound(window._model) != dict(values) or job.get("state") not in ("prepared", "incomplete"):
            # started, cancelled or ended in the Render window; a closed one doesn't keep up
            self._select(job["request_id"], lambda: self._prepared() if self.ready_question() else self._tell())
            return True
        if not (window._model.can_submit or window._model.can_continue):
            self._say("The render was not started. %s" % window._model.observation_note if window._model.observation_note
                      else "That render changed after you were asked, so it was not started. Ask for the render again.")
            return True
        self._connect()
        if window._model.form["profile_id"] not in window._profiles:
            # Prepared before this panel was opened: what this PC can render was not read yet.
            self._after(("capabilities",), lambda: self._submit(values))
            window._call("capabilities", "synapse_farm_capabilities", {})
        else:
            self._submit(values)
        return True

    def _submit(self, values):
        model = self._window._model
        if self._bound(model) != dict(values):
            self._say("That render changed after you were asked, so it was not started. Ask for the render again.")
            return
        if model.can_submit or model.can_continue:          # the button would prepare again otherwise
            self._after(("submit",), self._started)
            self._window._primary_action()
            self._unsent("The render was not started.")
        else:
            self._say("The render was not started. %s" % (
                model.observation_note or "Its settings changed. Ask for the render again."))

    def _tell_not_started(self, asked_in):
        from synapse.panel import prompt_drive
        job = self._window._model.job or {}
        asked = prompt_drive.talk(self._panel).waiting
        if job.get("state") != "prepared" or asked is not None and asked.action == "render_start":
            self._tell_and_offer(asked_in)          # it moved on meanwhile, or its question is shown again under this
        else:
            self._say(NOT_STARTED % _named(job))

    def _tell_and_offer(self, asked_in, also=""):
        self._tell()
        if also:
            self._say(also)
        if self._window._model.can_continue:
            self._asked_in[self._window._model.job["request_id"]] = asked_in
            self._ask(*self.ready_question())

    def _started(self):
        self._tell()
        self._follow()

    # -- progress ------------------------------------------------------------------------
    def _tell(self):
        now = self._state()
        report = ended_report(self._window._model.job)
        if report:
            self._say(report)
            return
        lines = [now["title"], now["note"]]
        under_way = progress_text(self._window._model.job)
        if under_way:
            lines.append(under_way)
        elif now["verified"] is not None and now["total"] and now["state"] not in ("prepared", "complete", *POLL_STATES):
            lines.append("%d of %d frames verified." % (now["verified"], now["total"]))
        self._say("\n".join(line for line in lines if line))

    def _follow(self):
        self._looks = 0
        self._following = (self._window._model.job or {}).get("request_id")
        self._timer.start(self.FIRST_MS)

    def _look(self):
        """Ask how the render is going, less often each time, until it ends."""
        model = self._window._model
        job = model.job or {}
        if self._following is None or job.get("request_id") != self._following:
            return
        if job.get("state") in POLL_STATES:
            self._looks += 1
            if job.get("revision") is None and self._looks > self.UNCONFIRMED_LOOKS:
                self._following = None                  # the service never showed a record of it
                model.forget("SYNAPSE could not confirm that render and has stopped checking. It was never started. "
                             "Ask for the render again.")
                self._window._update_recent()
                self._window._refresh_state()
                self._say(model.observation_note)
                return
            if not model.pending:
                self._window._call("job", "synapse_farm_job", {"request_id": self._following})
            self._timer.start(min(self.LONGEST_MS, max(self.FIRST_MS, int(self._timer.interval() * 1.3))))
            return
        asked_in, self._following = self._asked_in.get(self._following), None
        self._prepared() if job.get("state") == "prepared" else self._tell_and_offer(asked_in)

    def _jobs(self, then) -> bool:
        window = self._window
        if window._model.pending or self._then is not None:
            self._say(WAIT)
            return True
        self._connect()

        def read():
            if self._not_reached() and not again:       # the connection may have been made a moment ago
                again.append(True)
                self._after(("again",), read)       # another question waits until this one is answered
                QtCore.QTimer.singleShot(self.AGAIN_MS, send)
            else:
                then()

        def send():
            self._after(("jobs",), read)
            window._call("jobs", "synapse_farm_jobs", {"limit": 20})
        again = []
        send()
        return True

    def _not_reached(self) -> bool:
        return self._window._history_note == str(NOT_REACHED)

    def _no_list(self) -> bool:
        """The list of renders could not be read, so what is running is not known."""
        if self._not_reached():
            self._say(NO_CONNECTION)
        elif self._window._history_note:
            self._say("The list of renders could not be read. %s" % self._window._history_note)
        return bool(self._window._history_note)

    def said_no(self, values):
        """The start of this render was declined. It stays prepared, but nobody means it by "the render"."""
        self._no.add(values.get("request_id"))

    def _sorted_out(self) -> tuple:
        """``(under way, waiting, ended)``, the newest first in each.

        A prepared render keeps that state for good. It is still waiting for its start only when nobody said no to
        it and no render that was made after it has been started."""
        jobs = sorted(self._window._model.jobs.values(), key=_changed, reverse=True)
        under_way = [job for job in jobs if job.get("state") in POLL_STATES]
        ended = [job for job in jobs if job.get("state") in _ENDED]
        started = max((_made(job) for job in [*under_way, *ended] if job.get("state") != "preparing" and (
            job.get("state") not in ("failed", "cancelled") or job.get("verified_frames"))), default="")
        waiting = [job for job in jobs if job.get("state") == "prepared" and job["request_id"] not in self._no
                   and _made(job) >= started]
        return under_way, waiting, ended

    def _live(self) -> dict:
        """Renders that have not ended, by a name an artist can tell apart."""
        under_way, waiting, _ended = self._sorted_out()
        out = {}
        for job in sorted(under_way + waiting, key=_changed, reverse=True):
            plan = job.get("plan") if isinstance(job.get("plan"), dict) else {}
            name = "%s, %s, %s" % (ntpath.basename(str(plan.get("source_hip") or "Render")),
                                   str(job["state"]).replace("_", " "), job["request_id"][:6])
            out[name] = job["request_id"]
        return out

    def _none(self):
        self._say(ONLY_PREPARED if any(job.get("state") == "prepared" for job in self._window._model.jobs.values()) else NONE)

    def status(self, _values) -> bool:
        """The render that is going, else the one that ended last or still waits for its start: the morning question."""
        here = self._here()

        def told():
            if self._no_list():
                return
            under_way, waiting, ended = self._sorted_out()
            if waiting and not under_way and (not ended or _made(waiting[0]) >= _changed(ended[0])):
                self._select(waiting[0]["request_id"], lambda: self._tell_not_started(here))
            elif under_way or ended:
                also = ALSO_PREPARED % _named(waiting[0]) if waiting else ""
                self._select([*under_way, *ended][0]["request_id"], lambda: self._tell_and_offer(here, also))
            else:
                self._none()
        return self._jobs(told)

    def _select(self, request_id, then):
        window = self._window
        if window._model.pending:                   # the Render window sent something meanwhile
            self._say(WAIT)
            return
        if (window._model.job or {}).get("request_id") != request_id:
            window._model.select_job(request_id)
            window._write_form()

        def read():
            if (window._model.job or {}).get("request_id") == request_id:
                then()
            else:
                self._say("Another render was chosen in the Render window meanwhile, so nothing was done. Ask again.")
        self._after(("job",), read)
        window._call("job", "synapse_farm_job", {"request_id": request_id})

    # -- cancel ---------------------------------------------------------------------------
    def cancel(self, values) -> bool:
        """The only render that has not ended stops at once. With more, it asks which."""
        chat = self._chat

        def chosen():
            from synapse.panel import prompt_drive
            if self._no_list():
                return
            live, named = self._live(), values.get("job")
            if named:                               # its state may have changed since, its id has not
                live = {name: job for name, job in live.items() if name.rpartition(", ")[2] == named.rpartition(", ")[2]}
                if not live:
                    self._say("That render has ended, so nothing was cancelled.")
                    return
            if len(live) == 1:
                self._select(next(iter(live.values())), self._stop)
            elif live and self._chat is not chat:
                self._say("More than one render has not ended, so none was cancelled. Ask again to choose one.")
            elif live:
                prompt_drive.ask(self._panel, Question("render_cancel", {}, "job", tuple(live)))
            else:
                self._none()
        return self._jobs(chosen)

    def _stop(self):
        if not self._state()["can_cancel"]:
            self._tell()
            return
        self._after(("cancel",), self._started)
        self._window._cancel()
        self._unsent("The render was not cancelled.")
