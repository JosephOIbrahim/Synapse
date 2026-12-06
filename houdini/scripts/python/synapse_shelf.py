"""
Synapse Design System — Shelf Callbacks

Python functions invoked by synapse.shelf toolbar buttons.
Runs inside Houdini's embedded Python, so `hou` is available globally.

All functions are safe to call at any time — they handle missing
selections, empty scenes, and connection failures gracefully.
"""

import hou
import json
import os
import time


# ── Helpers ────────────────────────────────────────────────────

def _copy_to_clipboard(text):
    """Copy text to the system clipboard via Qt.

    PySide6-first: current Houdini (21/22) ships PySide6 only, so the older
    PySide2-only path silently returned False on the live runtime and nothing
    reached the clipboard. PySide2 is KEPT as a fallback for legacy builds --
    the repo idiom (panel/chat_panel.py) is PySide6 with a PySide2 except.
    """
    try:
        from PySide6 import QtWidgets
    except ImportError:
        try:
            from PySide2 import QtWidgets
        except ImportError:
            return False
    app = QtWidgets.QApplication.instance()
    if app:
        app.clipboard().setText(text)
        return True
    return False


def _notify(title, message, severity=hou.severityType.Message):
    """Show a Houdini notification dialog."""
    hou.ui.displayMessage(message, title=title, severity=severity)


def _node_summary(node):
    """Build a compact summary dict for a single node."""
    info = {
        "path": node.path(),
        "type": node.type().name(),
        "name": node.name(),
    }

    # Collect modified parameters (non-default values)
    modified = {}
    for parm_template in node.type().parmTemplates():
        pname = parm_template.name()
        try:
            parm = node.parm(pname)
            if parm is None:
                continue
            if not parm.isAtDefault():
                # Use evalParm on the node to avoid bare eval() call
                modified[pname] = node.evalParm(pname)
        except Exception:
            continue

    if modified:
        info["modified_parms"] = modified

    # Input connections
    inputs = []
    for conn in node.inputConnections():
        inputs.append({
            "from": conn.inputNode().path(),
            "output_index": conn.outputIndex(),
            "input_index": conn.inputIndex(),
        })
    if inputs:
        info["inputs"] = inputs

    # Warnings/errors
    warnings = node.warnings()
    errors = node.errors()
    if warnings:
        info["warnings"] = warnings
    if errors:
        info["errors"] = errors

    return info


# ── Shelf Functions ───────────────────────────────────────────

_PANEL_SPLIT_FRACTION = 0.62   # the Network Editor keeps this share of the width


def _open_beside(pane, interface_name):
    """Split ``pane`` and open the panel in the new pane to its right, leaving
    every tab of ``pane`` where it is. Returns the new tab, or None when the
    pane could not be split (the caller then docks the old way).

    hou.Pane.splitHorizontally() (22.0.400) adds a pane to the right holding
    one tab of the current tab's type; the panel tab is created there with its
    interface, then that copy is closed.
    """
    copies = []
    try:
        new_pane = pane.splitHorizontally()
        copies = list(new_pane.tabs())
        tab = new_pane.createTab(
            hou.paneTabType.PythonPanel,
            python_panel_interface=interface_name,
        )
    except Exception as exc:
        print("SYNAPSE: could not open the panel beside the Network Editor (%s); "
              "opening it as a tab instead." % exc)
        # A split that worked leaves Houdini's copy of the editor in a pane of
        # its own; close it (later, as below) so no stray split stays behind.
        if copies:
            def _drop_copies():
                for copy in copies:
                    try:
                        copy.close()
                    except Exception:
                        pass   # the copy stays; nothing else depends on it
            _later(_drop_copies)
        return None
    # The panel exists now. Nothing below may send the caller back to docking a
    # second one.
    #
    # Houdini's copy is closed on a later turn of the event loop, never in this
    # call. Closing the freshly copied Network Editor in the same call that
    # built the panel beside it crashed Houdini 22.0.400 within seconds, twice
    # (Qt fatal "Cannot make QOpenGLContext current in a different thread");
    # the same close made one event-loop turn later did not.
    def _finish():
        for step in ([copy.close for copy in copies] + [tab.setIsCurrentTab]
                     + [lambda: pane.setSplitFraction(_PANEL_SPLIT_FRACTION)]):
            try:
                step()
            except Exception:
                pass   # a copy left open, or the even split Houdini made, stands
    _later(_finish)
    return tab


def _later(fn):
    """Run ``fn`` on the main thread once the event loop turns; at once when
    there is no event loop to wait for."""
    try:
        import hdefereval
        hdefereval.executeDeferred(fn)
    except Exception:
        fn()


def open_panel():
    """Open the Synapse AI Co-Pilot panel in a new pane tab."""
    # Look for existing Synapse panel type
    panel_type = None
    for pt in hou.pypanel.interfacesInFile(
        hou.findFile("python_panels/synapse_panel.pypanel") or ""
    ):
        if pt.name() == "synapse_panel":
            panel_type = pt
            break

    if panel_type is None:
        # Try to install it
        try:
            pypanel_path = hou.findFile("python_panels/synapse_panel.pypanel")
            if pypanel_path:
                hou.pypanel.installFile(pypanel_path)
                for pt in hou.pypanel.interfaces():
                    if pt.name() == "synapse_panel":
                        panel_type = pt
                        break
        except Exception:
            pass

    if panel_type is None:
        _notify(
            "Synapse Panel",
            "Couldn't find the Synapse panel.\n\n"
            "Install the Synapse package, then restart Houdini:\n"
            "  python scripts/install_synapse_package.py",
            hou.severityType.Warning,
        )
        return

    # Prefer a DOCKED home over a floating window (BP2-PANELTRUTH T3). A floating
    # PythonPanel does not survive a Houdini restart unless the desktop is saved;
    # a tab docked into an existing pane does. Three branches, in preference order.
    desktop = hou.ui.curDesktop()

    # 1) A Synapse tab is already open -> just surface it, never a second window.
    for tab in desktop.paneTabs():
        if (tab.type() == hou.paneTabType.PythonPanel
                and tab.activeInterface() is not None
                and tab.activeInterface().name() == "synapse_panel"):
            tab.setIsCurrentTab()
            return

    # 2) Dock a new PythonPanel tab so it lives in the layout, not a loose
    #    window. Beside the Network Editor, in its own split, never as a tab on
    #    top of it: a tab in the editor's pane hides the network the artist is
    #    working in. Failing a split, into the editor's pane; with no editor,
    #    into any existing pane.
    anchor = desktop.paneTabOfType(hou.paneTabType.NetworkEditor)
    pane = anchor.pane() if anchor is not None else (
        desktop.panes()[0] if desktop.panes() else None)
    if anchor is not None and pane is not None:
        if _open_beside(pane, panel_type.name()) is not None:
            return
    if pane is not None:
        # Choose the interface before the default QuickStart pane can set its
        # native minimum width, which can survive a later interface switch.
        tab = pane.createTab(
            hou.paneTabType.PythonPanel,
            python_panel_interface=panel_type.name(),
        )
        # Beside a Network Editor that could not be split, the panel is a tab
        # behind it: the network stays in front. With no editor, it is the
        # tab in front.
        (anchor if anchor is not None else tab).setIsCurrentTab()
        return

    # 3) Float ONLY when there is no pane to dock into.
    desktop.createFloatingPaneTab(
        hou.paneTabType.PythonPanel,
        size=(320, 600),
        python_panel_interface=panel_type.name(),
    )


def inspect_selection():
    """Analyze selected nodes and copy structured context to clipboard."""
    selected = hou.selectedNodes()

    if not selected:
        _notify(
            "Inspect Selection",
            "No nodes selected.\n\nSelect one or more nodes and try again.",
        )
        return

    results = []
    for node in selected:
        results.append(_node_summary(node))

    context = {
        "type": "selection_inspection",
        "timestamp": time.time(),
        "hip_file": hou.hipFile.name(),
        "node_count": len(results),
        "nodes": results,
    }

    text = json.dumps(context, indent=2, default=str, sort_keys=True)
    if _copy_to_clipboard(text):
        _notify(
            "Inspect Selection",
            "Copied {} node{} to clipboard.\n\n"
            "Paste into Claude for analysis.".format(
                len(results), "s" if len(results) != 1 else ""
            ),
        )
    else:
        _notify(
            "Inspect Selection",
            "Couldn't access clipboard.\n\n"
            "Node data:\n{}".format(text[:2000]),
        )


def inspect_scene():
    """Analyze the full scene structure and copy to clipboard."""
    scene = {
        "type": "scene_inspection",
        "timestamp": time.time(),
        "hip_file": hou.hipFile.name(),
        "frame": hou.frame(),
        "fps": hou.fps(),
        "frame_range": list(hou.playbar.frameRange()),
    }

    # Walk top-level contexts
    contexts = {}
    for context_path in ["/obj", "/stage", "/out", "/shop", "/ch"]:
        try:
            context_node = hou.node(context_path)
            if context_node is None:
                continue
            children = context_node.children()
            if children:
                contexts[context_path] = []
                for child in children:
                    entry = {
                        "name": child.name(),
                        "type": child.type().name(),
                    }
                    warn_count = len(child.warnings())
                    err_count = len(child.errors())
                    if warn_count:
                        entry["warnings"] = warn_count
                    if err_count:
                        entry["errors"] = err_count
                    contexts[context_path].append(entry)
        except Exception:
            continue

    scene["contexts"] = contexts

    # Count total nodes
    total = sum(len(v) for v in contexts.values())
    scene["total_top_level_nodes"] = total

    text = json.dumps(scene, indent=2, default=str, sort_keys=True)
    if _copy_to_clipboard(text):
        _notify(
            "Inspect Scene",
            "Copied scene overview to clipboard.\n"
            "{} top-level nodes across {} contexts.\n\n"
            "Paste into Claude for analysis.".format(
                total, len(contexts)
            ),
        )
    else:
        _notify(
            "Inspect Scene",
            "Couldn't access clipboard.\n\n"
            "Scene data:\n{}".format(text[:2000]),
        )


def copy_last_result():
    """Copy last Synapse execution result from hou.session to clipboard."""
    result = getattr(hou.session, "_synapse_last_result", None)

    if result is None:
        _notify(
            "Last Result",
            "No Synapse results stored yet.\n\n"
            "Execute a Synapse command first.",
        )
        return

    if isinstance(result, dict):
        text = json.dumps(result, indent=2, default=str, sort_keys=True)
    else:
        text = str(result)

    if _copy_to_clipboard(text):
        _notify(
            "Last Result",
            "Copied last Synapse result to clipboard.\n\n"
            "Preview:\n{}".format(text[:500]),
        )
    else:
        _notify(
            "Last Result",
            "Couldn't access clipboard.\n\n"
            "Result:\n{}".format(text[:2000]),
        )


def health_check():
    """Run a basic scene health check and copy results to clipboard."""
    issues = []

    # Check for nodes with errors
    error_nodes = []
    for context_path in ["/obj", "/stage", "/out"]:
        try:
            context_node = hou.node(context_path)
            if context_node is None:
                continue
            for child in context_node.allSubChildren():
                errs = child.errors()
                if errs:
                    error_nodes.append({
                        "path": child.path(),
                        "errors": errs,
                    })
        except Exception:
            continue

    if error_nodes:
        issues.append({
            "severity": "error",
            "category": "node_errors",
            "message": "{} node{} with errors".format(
                len(error_nodes), "s" if len(error_nodes) != 1 else ""
            ),
            "nodes": error_nodes[:20],
        })

    # Check for nodes with warnings
    warning_nodes = []
    for context_path in ["/obj", "/stage", "/out"]:
        try:
            context_node = hou.node(context_path)
            if context_node is None:
                continue
            for child in context_node.allSubChildren():
                warns = child.warnings()
                if warns:
                    warning_nodes.append({
                        "path": child.path(),
                        "warnings": warns,
                    })
        except Exception:
            continue

    if warning_nodes:
        issues.append({
            "severity": "warning",
            "category": "node_warnings",
            "message": "{} node{} with warnings".format(
                len(warning_nodes), "s" if len(warning_nodes) != 1 else ""
            ),
            "nodes": warning_nodes[:20],
        })

    # Check render output paths
    for rop in (hou.node("/out") or hou.node("/stage")).children() if hou.node("/out") or hou.node("/stage") else []:
        try:
            if rop.type().name() in ("karma", "usdrender_rop", "ifd"):
                out_parm = rop.parm("picture") or rop.parm("outputimage")
                if out_parm:
                    out_path = out_parm.unexpandedString()
                    if not out_path or out_path == "ip":
                        issues.append({
                            "severity": "info",
                            "category": "render_output",
                            "message": "ROP {} has no file output set".format(
                                rop.path()
                            ),
                        })
        except Exception:
            continue

    # Check HIP file saved state
    if hou.hipFile.hasUnsavedChanges():
        issues.append({
            "severity": "info",
            "category": "unsaved_changes",
            "message": "HIP file has unsaved changes",
        })

    report = {
        "type": "health_check",
        "timestamp": time.time(),
        "hip_file": hou.hipFile.name(),
        "issue_count": len(issues),
        "status": "clean" if not issues else "issues_found",
        "issues": issues,
    }

    text = json.dumps(report, indent=2, default=str, sort_keys=True)
    if _copy_to_clipboard(text):
        if issues:
            _notify(
                "Health Check",
                "Found {} issue{}. Copied to clipboard.\n\n"
                "Paste into Claude for recommendations.".format(
                    len(issues), "s" if len(issues) != 1 else ""
                ),
                hou.severityType.Warning,
            )
        else:
            _notify(
                "Health Check",
                "Scene looks clean. No issues found.",
            )
    else:
        _notify(
            "Health Check",
            "Couldn't access clipboard.\n\n"
            "Report:\n{}".format(text[:2000]),
        )


def generate_docs():
    """Generate documentation for selected nodes and copy to clipboard."""
    selected = hou.selectedNodes()

    if not selected:
        _notify(
            "Generate Docs",
            "No nodes selected.\n\nSelect nodes to document.",
        )
        return

    docs = []
    for node in selected:
        doc = {
            "name": node.name(),
            "path": node.path(),
            "type": node.type().name(),
            "type_label": node.type().description(),
        }

        # Help text
        help_text = node.type().helpUrl()
        if help_text:
            doc["help_url"] = help_text

        # All parameters grouped by folder
        parm_groups = {}
        current_folder = "General"
        for pt in node.type().parmTemplates():
            if pt.type() == hou.parmTemplateType.FolderSet:
                continue
            if pt.type() == hou.parmTemplateType.Folder:
                current_folder = pt.label()
                continue
            pname = pt.name()
            parm = node.parm(pname)
            if parm is None:
                continue
            entry = {
                "name": pname,
                "label": pt.label(),
                "value": node.evalParm(pname),
                "is_default": parm.isAtDefault(),
            }
            if current_folder not in parm_groups:
                parm_groups[current_folder] = []
            parm_groups[current_folder].append(entry)

        doc["parameters"] = parm_groups

        # Input/output connections
        doc["inputs"] = [
            {"from": c.inputNode().path(), "index": c.inputIndex()}
            for c in node.inputConnections()
        ]
        doc["outputs"] = [
            {"to": c.outputNode().path(), "index": c.outputIndex()}
            for c in node.outputConnections()
        ]

        docs.append(doc)

    result = {
        "type": "node_documentation",
        "timestamp": time.time(),
        "hip_file": hou.hipFile.name(),
        "node_count": len(docs),
        "nodes": docs,
    }

    text = json.dumps(result, indent=2, default=str, sort_keys=True)
    if _copy_to_clipboard(text):
        _notify(
            "Generate Docs",
            "Generated documentation for {} node{}.\n"
            "Copied to clipboard.\n\n"
            "Paste into Claude or save to file.".format(
                len(docs), "s" if len(docs) != 1 else ""
            ),
        )
    else:
        _notify(
            "Generate Docs",
            "Couldn't access clipboard.\n\n"
            "Documentation:\n{}".format(text[:2000]),
        )


def project_setup():
    """Initialize SYNAPSE project structure for the current scene.

    Creates claude/ directories, seeds memory files, loads existing context,
    and copies handshake payload to clipboard. Idempotent -- safe to run
    multiple times.
    """
    hip_path = hou.hipFile.path()
    hip_dir = os.path.dirname(hip_path)
    hip_name = hou.hipFile.basename()
    job_path = hou.getenv("JOB", hip_dir)

    # Try the installed synapse package first
    try:
        from synapse.memory.scene_memory import (
            ensure_scene_structure,
            load_full_context,
        )
        paths = ensure_scene_structure(hip_path, job_path)
        ctx = load_full_context(hip_dir, job_path)
    except ImportError:
        # Synapse package not installed -- basic directory setup
        project_dir = os.path.join(job_path, "claude")
        scene_dir = os.path.join(hip_dir, "claude")
        os.makedirs(project_dir, exist_ok=True)
        os.makedirs(scene_dir, exist_ok=True)
        paths = {"project_dir": project_dir, "scene_dir": scene_dir}
        ctx = {
            "summary": "Synapse package not installed -- basic setup only.",
            "agent": {},
        }
    except Exception as e:
        _notify(
            "Project Setup",
            "Memory setup hit a snag: {}\n\n"
            "Basic directories will still be created.".format(e),
            hou.severityType.Warning,
        )
        project_dir = os.path.join(job_path, "claude")
        scene_dir = os.path.join(hip_dir, "claude")
        os.makedirs(project_dir, exist_ok=True)
        os.makedirs(scene_dir, exist_ok=True)
        paths = {"project_dir": project_dir, "scene_dir": scene_dir}
        ctx = {"summary": "Error loading memory.", "agent": {}}

    # Build handshake payload
    lines = [
        "SYNAPSE CONNECT",
        "=" * 50,
        "Scene: {}".format(hip_name),
        "HIP: {}".format(hip_path),
        "JOB: {}".format(job_path),
        "FPS: {} | Range: {}".format(hou.fps(), list(hou.playbar.frameRange())),
        "Frame: {}".format(hou.frame()),
        "",
        "-- MEMORY --",
        str(ctx.get("summary", "No memory loaded."))[:4000],
        "",
        "=" * 50,
    ]
    payload = "\n".join(lines)

    if _copy_to_clipboard(payload):
        agent = ctx.get("agent", {})
        msg = "Project structure ready -- context copied to clipboard."
        if agent.get("has_suspended_tasks"):
            msg += "\n\n{} suspended tasks from last session.".format(
                agent["suspended_count"]
            )
        _notify("Project Setup", msg)
    else:
        _notify(
            "Project Setup",
            "Directories created but couldn't access clipboard.\n\n"
            "Paths:\n{}".format(json.dumps(paths, indent=2, sort_keys=True)),
        )
