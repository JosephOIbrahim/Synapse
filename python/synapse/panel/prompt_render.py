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

from synapse.panel.render_presenter import POLL_STATES, job_presentation, prepared_summary
from synapse.prompts.conversation import Question

logger = logging.getLogger(__name__)

WAIT = "The last render request is still being answered. Try again in a moment."
NONE = "I don't see a render that is running or prepared."
_LIVE = POLL_STATES | {"prepared"}


def _prepared_at(job) -> str:
    """When the service made this render's copy of the scene, in this PC's time, or ""."""
    try:
        return datetime.fromisoformat(str(job["created_at"]).replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d %H:%M")
    except (KeyError, ValueError, OSError, OverflowError):
        return ""


class PromptedRender(QtCore.QObject):
    FIRST_MS, LONGEST_MS = 2000, 15000
    UNCONFIRMED_LOOKS = 8                               # about 50 seconds

    def __init__(self, panel):
        super().__init__(panel if isinstance(panel, QtCore.QObject) else None)
        self._panel, self._need, self._then, self._following = panel, set(), None, None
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
        width, height = values.get("resolution") or (form["width"], form["height"])
        return ("Prepare a render? %s at %dx%d, %s samples. This copies the saved scene and checks it. "
                "Nothing renders until you say yes a second time." % (
                    "Frames %s" % values["frames"] if values.get("frames") else "The scene's own frame range",
                    width, height, values.get("samples", form["samples"])))

    def prepare(self, values) -> bool:
        window = self._window
        if window._model.pending or self._then is not None or "inspect" in window._inflight:
            self._say(WAIT)                         # an inspection under way may be of the scene before
            return True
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
        given = {k: values[k] for k in ("frames", "samples") if values.get(k)}
        if not values.get("frames") and window._inspected_frames:
            given["frames"] = window._inspected_frames      # "the scene's own", not those of the render before
        if values.get("resolution"):
            given["width"], given["height"] = values["resolution"]
        model.edit(given)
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
        """``(question, plan)`` for the prepared render, or None. The text and what a yes starts come from one
        record. With ``asked``, a waiting question's values: that question's own text, or None when the window
        holds another render by now."""
        window = getattr(self._panel, "_render_workspace_dialog", None)
        if window is None or not (asked or window._model.can_submit):
            return None
        job = window._model.job or {}
        if asked and (job.get("request_id"), job.get("digest")) != (asked.get("request_id"), asked.get("digest")):
            return None
        return Question("render_start", {"request_id": job["request_id"], "digest": job["digest"]}), self.start_plan()

    def start_plan(self) -> str:
        job = self._window._model.job or {}
        scene = ntpath.basename(str((job.get("plan") or {}).get("source_hip") or ""))
        lines = ["Scene: %s" % scene if scene else "", prepared_summary(job)]
        if _prepared_at(job):
            lines.insert(1, "Prepared: %s, from the scene as it was saved then" % _prepared_at(job))
        return "%s\n\nStart rendering?" % "\n".join(line for line in lines if line)

    def start(self, values) -> bool:
        window, job = self._window, self._window._model.job or {}
        if window._model.pending or self._then is not None:
            self._say(WAIT)
            return True
        if (job.get("request_id"), job.get("digest")) != (values.get("request_id"), values.get("digest")):
            self._say("That render changed after you were asked, so it was not started. Ask for the render again.")
            return True
        if job.get("state") != "prepared":          # started or cancelled in the Render window; a closed one doesn't keep up
            self._select(job["request_id"], lambda: self._prepared() if self.ready_question() else self._tell())
            return True
        if not window._model.can_submit:
            self._say("The render was not started. %s" % window._model.observation_note if window._model.observation_note
                      else "That render changed after you were asked, so it was not started. Ask for the render again.")
            return True
        if window._model.form["profile_id"] not in window._profiles:
            # Prepared before this panel was opened: what this PC can render was not read yet.
            self._after(("capabilities",), lambda: self._submit(values))
            window._call("capabilities", "synapse_farm_capabilities", {})
        else:
            self._submit(values)
        return True

    def _submit(self, values):
        job = self._window._model.job or {}
        if (job.get("request_id"), job.get("digest")) != (values.get("request_id"), values.get("digest")):
            self._say("That render changed after you were asked, so it was not started. Ask for the render again.")
            return
        if self._window._model.can_submit:          # the button would prepare again otherwise
            self._after(("submit",), self._started)
            self._window._primary_action()
            self._unsent("The render was not started.")
        else:
            self._say("The render was not started. %s" % (
                self._window._model.observation_note or "Its settings changed. Ask for the render again."))

    def _started(self):
        self._tell()
        self._follow()

    # -- progress ------------------------------------------------------------------------
    def _tell(self):
        now = self._state()
        lines = [now["title"], now["note"]]
        if now["verified"] is not None and now["total"] and now["state"] not in ("prepared", "complete"):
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
        self._following = None
        self._prepared() if job.get("state") == "prepared" else self._tell()

    def _jobs(self, then) -> bool:
        window = self._window
        if window._model.pending or self._then is not None:
            self._say(WAIT)
            return True
        self._after(("jobs",), then)
        window._call("jobs", "synapse_farm_jobs", {"limit": 20})
        return True

    def _no_list(self) -> bool:
        """The list of renders could not be read, so what is running is not known."""
        if self._window._history_note:
            self._say("The list of renders could not be read. %s" % self._window._history_note)
        return bool(self._window._history_note)

    def _live(self) -> dict:
        """Renders that have not ended, by a name an artist can tell apart."""
        out = {}
        for job in sorted(self._window._model.jobs.values(), key=lambda j: str(j.get("updated_at") or ""), reverse=True):
            if job.get("state") in _LIVE:
                plan = job.get("plan") if isinstance(job.get("plan"), dict) else {}
                name = "%s, %s, %s" % (ntpath.basename(str(plan.get("source_hip") or "Render")),
                                       str(job["state"]).replace("_", " "), job["request_id"][:6])
                out[name] = job["request_id"]
        return out

    def status(self, _values) -> bool:
        def told():
            if self._no_list():
                return
            live = self._live()
            if not live:
                self._say(NONE)
                return
            self._select(next(iter(live.values())), self._tell)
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
                self._say(NONE)
        return self._jobs(chosen)

    def _stop(self):
        if not self._state()["can_cancel"]:
            self._tell()
            return
        self._after(("cancel",), self._started)
        self._window._cancel()
        self._unsent("The render was not cancelled.")
