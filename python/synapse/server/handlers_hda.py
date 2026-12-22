"""
Synapse HDA Handler Mixin

Handlers for Houdini Digital Asset (HDA) creation, parameter promotion,
help documentation, and high-level packaging from AI prompts.
"""

import keyword
import os
import re
import time
from typing import Dict, Optional

try:
    import hou
    HOU_AVAILABLE = True
except ImportError:
    HOU_AVAILABLE = False

from ..core.aliases import resolve_param, resolve_param_with_default
from .handler_helpers import _HOUDINI_UNAVAILABLE
from .node_placement import arrange_children

# Valid HDA categories — Houdini's node context names
_VALID_CATEGORIES = frozenset({
    "Sop", "Object", "Driver", "Lop", "Top",
    "Dop", "Cop2", "Chop", "Vop", "Shop",
})

# A Houdini parameter name: ASCII letters, digits and underscores, not
# starting with a digit. Checked with fullmatch, so no trailing newline.
_PARM_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*", re.ASCII)

# The callback forms hda_promote_parm accepts: a function name in the HDA's
# PythonModule, bare or as Houdini's own idiom ``hou.phm().name(kwargs)``.
# Anything else is refused, so no caller text is ever written as Python.
_CALLBACK_RE = re.compile(
    r"(?:hou\.phm\(\)\.)?(?P<name>[A-Za-z_][A-Za-z0-9_]*)(?:\((?P<args>kwargs)?\))?",
    re.ASCII)


def _promote_callback_script(callback) -> Optional[str]:
    """The Python callback script for a promoted parm, built by SYNAPSE.

    ``callback`` names a function in the HDA's PythonModule (``on_change``,
    ``hou.phm().on_change(kwargs)`` or ``hou.phm().on_change()``). The script
    written to the parm is generated here from that name alone; free Python
    is refused. Returns None when no callback was asked for.
    """
    if callback is None or callback == "":
        return None
    match = _CALLBACK_RE.fullmatch(callback.strip()) if isinstance(callback, str) else None
    # A dunder name (__import__, __class__, __builtins__) is a module or object
    # internal, never a callback an artist wrote in the PythonModule.
    if match is not None and (match.group("name").startswith("__")
                              or keyword.iskeyword(match.group("name"))):
        match = None
    if match is None:
        raise ValueError(
            "The callback has to name a function in the HDA's Python module, "
            "like 'on_change' or 'hou.phm().on_change(kwargs)'. Put the code "
            "in that function (the HDA's PythonModule section) and pass its name."
        )
    name = match.group("name")
    # A bare name gets Houdini's usual kwargs; an explicit call keeps its form.
    has_call = callback.strip().endswith(")")
    args = (match.group("args") or "") if has_call else "kwargs"
    return "hou.phm().%s(%s)" % (name, args)


class HdaHandlerMixin:
    """Mixin providing HDA creation, parameter promotion, help, and packaging handlers."""

    def _handle_hda_create(self, payload: Dict) -> Dict:
        """Convert a subnet into a Houdini Digital Asset (HDA).

        Wraps node.createDigitalAsset() with metadata setup and file installation.
        The entire operation runs inside an undo group for safe rollback.

        Payload:
            subnet_path (str, required): Path to the subnet node to convert.
            operator_name (str, required): Internal operator type name (e.g. 'my_tool').
            operator_label (str, required): Human-readable label (e.g. 'My Tool').
            category (str, required): Node category — Sop, Object, Driver, Lop, Top, etc.
            version (str): SemVer version string (default: '1.0.0').
            save_path (str, required): File path to save the .hda file.
            min_inputs (int): Minimum number of inputs (default: 0).
            max_inputs (int): Maximum number of inputs (default: 1).
            icon (str): Optional icon name (e.g. 'SOP_subnet').
        """
        if not HOU_AVAILABLE:
            raise RuntimeError(_HOUDINI_UNAVAILABLE)

        subnet_path = resolve_param(payload, "subnet_path")
        operator_name = resolve_param(payload, "operator_name")
        operator_label = resolve_param(payload, "operator_label")
        category = resolve_param(payload, "category")
        version = resolve_param_with_default(payload, "version", "1.0.0")
        save_path = resolve_param(payload, "save_path")
        min_inputs = int(resolve_param_with_default(payload, "min_inputs", 0))
        max_inputs = int(resolve_param_with_default(payload, "max_inputs", 1))
        icon = resolve_param_with_default(payload, "icon", None)

        # Validate category
        if category not in _VALID_CATEGORIES:
            raise ValueError(
                f"'{category}' isn't a valid HDA category -- "
                f"use one of: {', '.join(sorted(_VALID_CATEGORIES))}"
            )

        from .main_thread import run_on_main

        def _on_main():
            node = hou.node(subnet_path)
            if node is None:
                raise ValueError(
                    f"Couldn't find subnet at {subnet_path} -- "
                    "make sure the path points to an existing subnet node"
                )

            with hou.undos.group("synapse_hda_create"):
                # Build the full operator type: category/operator_name
                full_type = f"{category}/{operator_name}"

                hda_node = node.createDigitalAsset(
                    name=operator_name,
                    hda_file_name=save_path,
                    description=operator_label,
                    min_num_inputs=min_inputs,
                    max_num_inputs=max_inputs,
                )

                # Set metadata on the HDA definition
                definition = hda_node.type().definition()
                if definition is not None:
                    definition.setVersion(version)
                    definition.setComment(operator_label)
                    # Set extra metadata via sections or info
                    try:
                        definition.setExtraInfo(
                            f"author=synapse;version={version};"
                            f"created={time.strftime('%Y-%m-%d %H:%M:%S')}"
                        )
                    except Exception:
                        pass  # Extra info is best-effort

                    if icon:
                        try:
                            definition.setIcon(icon)
                        except Exception:
                            pass  # Icon setting is best-effort

                # Install the HDA file
                hou.hda.installFile(save_path)

            return {
                "status": "ok",
                "hda_path": hda_node.path(),
                "operator_type": full_type,
                "save_path": save_path,
            }

        return run_on_main(_on_main, label="hda:_handle_hda_create")

    def _handle_hda_promote_parm(self, payload: Dict) -> Dict:
        """Promote an internal node parameter to the HDA interface.

        Uses hou.HDADefinition.setParmTemplateGroup() to modify the HDA's
        parameter interface. Creates channel references from the promoted
        parameter to the internal node parameter.

        Idempotent: re-promoting the same parameter updates rather than duplicates.

        Payload:
            hda_path (str, required): Path to the HDA instance node.
            internal_node (str, required): Relative path to internal node (e.g. 'scatter1').
            parm_name (str, required): Parameter name on the internal node.
            label (str): Optional label override for the promoted parameter.
            folder (str): Optional folder/tab name to place the parameter in.
            callback (str): Optional name of a function in the HDA's Python
                module ('on_change' or 'hou.phm().on_change(kwargs)'). SYNAPSE
                writes the callback script from the name; free Python is refused.
            conditions (dict): Optional visibility conditions.
        """
        if not HOU_AVAILABLE:
            raise RuntimeError(_HOUDINI_UNAVAILABLE)

        hda_path = resolve_param(payload, "hda_path")
        internal_node_name = resolve_param(payload, "internal_node")
        parm_name = resolve_param(payload, "parm_name")
        label = resolve_param_with_default(payload, "label", None)
        folder = resolve_param_with_default(payload, "folder", None)
        callback = resolve_param_with_default(payload, "callback", None)
        conditions = resolve_param_with_default(payload, "conditions", None)

        # Checked before Houdini is touched: the promoted parm's name, and the
        # callback script, which SYNAPSE builds from a function name.
        promoted_name = f"{internal_node_name}_{parm_name}"
        if not (isinstance(parm_name, str) and _PARM_NAME_RE.fullmatch(parm_name)
                and _PARM_NAME_RE.fullmatch(promoted_name)):
            raise ValueError(
                f"'{promoted_name}' can't be a parameter name -- the internal node "
                "and parameter names may use only letters, digits and underscores"
            )
        callback_script = _promote_callback_script(callback)

        from .main_thread import run_on_main

        def _on_main():
            hda_node = hou.node(hda_path)
            if hda_node is None:
                raise ValueError(
                    f"Couldn't find HDA node at {hda_path} -- "
                    "make sure the path points to an existing HDA instance"
                )

            definition = hda_node.type().definition()
            if definition is None:
                raise ValueError(
                    f"The node at {hda_path} doesn't appear to be an HDA -- "
                    "it has no HDA definition attached"
                )

            # Find the internal node
            internal_node = hda_node.node(internal_node_name)
            if internal_node is None:
                raise ValueError(
                    f"Couldn't find internal node '{internal_node_name}' inside "
                    f"{hda_path} -- check the relative path"
                )

            # Find the parameter on the internal node
            source_parm = internal_node.parm(parm_name)
            if source_parm is None:
                raise ValueError(
                    f"Couldn't find parameter '{parm_name}' on "
                    f"{internal_node.path()} -- check the parameter name"
                )

            # Get the parameter template from the source
            source_template = source_parm.parmTemplate()

            # Build the promoted parameter template (name checked above)
            promoted_label = label or source_template.label()

            # Clone the template with the new name
            promoted_template = source_template.clone()
            promoted_template.setName(promoted_name)
            promoted_template.setLabel(promoted_label)

            if callback_script:
                promoted_template.setScriptCallback(callback_script)
                promoted_template.setScriptCallbackLanguage(
                    hou.scriptLanguage.Python
                )

            # Get the current parm template group
            ptg = definition.parmTemplateGroup()

            # Check for idempotent update -- remove existing if present
            existing = ptg.find(promoted_name)
            if existing is not None:
                ptg.remove(promoted_name)

            # Add to folder if specified, otherwise add to root
            if folder:
                folder_template = ptg.findFolder(folder)
                if folder_template is None:
                    # Create the folder
                    new_folder = hou.FolderParmTemplate(
                        folder.lower().replace(" ", "_"),
                        folder,
                    )
                    new_folder.addParmTemplate(promoted_template)
                    ptg.append(new_folder)
                else:
                    ptg.appendToFolder(folder_template, promoted_template)
            else:
                ptg.append(promoted_template)

            # Apply the updated template group
            definition.setParmTemplateGroup(ptg)

            # Create channel reference from promoted parm to internal parm
            promoted_parm = hda_node.parm(promoted_name)
            if promoted_parm is not None:
                source_parm.set(
                    promoted_parm,
                    language=hou.exprLanguage.Hscript,
                    follow_parm_reference=False,
                )

            return {
                "status": "ok",
                "promoted_parm": promoted_name,
                "folder": folder or "(root)",
            }

        return run_on_main(_on_main, label="hda:_handle_hda_promote_parm")

    def _handle_hda_set_help(self, payload: Dict) -> Dict:
        """Set help documentation on an HDA.

        Generates Houdini wiki markup help content from structured inputs
        and stores it via HDA definition sections.

        Payload:
            hda_path (str, required): Path to the HDA instance node.
            summary (str): Short summary for the HDA.
            description (str): Full description (supports Houdini wiki markup).
            parameters_help (dict): Mapping of {parm_name: help_text}.
            tips (list): List of tip strings.
            author (str): Author name.
        """
        if not HOU_AVAILABLE:
            raise RuntimeError(_HOUDINI_UNAVAILABLE)

        hda_path = resolve_param(payload, "hda_path")
        summary = resolve_param_with_default(payload, "summary", None)
        description = resolve_param_with_default(payload, "description", None)
        parameters_help = resolve_param_with_default(payload, "parameters_help", None)
        tips = resolve_param_with_default(payload, "tips", None)
        author = resolve_param_with_default(payload, "author", None)

        from .main_thread import run_on_main

        def _on_main():
            hda_node = hou.node(hda_path)
            if hda_node is None:
                raise ValueError(
                    f"Couldn't find HDA node at {hda_path} -- "
                    "make sure the path points to an existing HDA instance"
                )

            definition = hda_node.type().definition()
            if definition is None:
                raise ValueError(
                    f"The node at {hda_path} doesn't appear to be an HDA -- "
                    "it has no HDA definition attached"
                )

            # Set the comment/summary
            if summary:
                definition.setComment(summary)

            # Build help card content in Houdini wiki markup
            help_lines = []

            if summary:
                help_lines.append(f"= {summary} =")
                help_lines.append("")

            if description:
                help_lines.append("#type: node")
                help_lines.append(f"#context: {definition.nodeTypeCategory().name()}")
                help_lines.append("")
                help_lines.append(description)
                help_lines.append("")

            if author:
                help_lines.append(f"@author {author}")
                help_lines.append("")

            if parameters_help and isinstance(parameters_help, dict):
                help_lines.append("@parameters")
                help_lines.append("")
                for pname, phelp in sorted(parameters_help.items()):
                    help_lines.append(f"{pname}:")
                    help_lines.append(f"    {phelp}")
                    help_lines.append("")

            if tips and isinstance(tips, list):
                help_lines.append("TIP:")
                for tip in tips:
                    help_lines.append(f"    * {tip}")
                help_lines.append("")

            help_content = "\n".join(help_lines)

            # Set help via the DialogScript section
            if help_content.strip():
                # Use the standard help section name
                definition.addSection("HelpText", help_content)

            return {
                "status": "ok",
                "help_set": True,
            }

        return run_on_main(_on_main, label="hda:_handle_hda_set_help")

    def _handle_hda_package(self, payload: Dict) -> Dict:
        """High-level orchestrator: create subnet, build HDA, promote params, set help.

        Group the work for the artist. An HDA file or definition may already
        have changed when creation fails. History cannot safely restore it.

        Payload:
            description (str, required): What the HDA should do.
            name (str, required): Operator name (e.g. 'scatter_on_surface').
            category (str, required): Node category (Sop, Object, Driver, Lop, Top).
            save_path (str, required): File path to save the .hda file.
            inputs (list): List of input descriptions (optional).
            promoted_parms (list): List of {node, parm, label} dicts (optional).
        """
        if not HOU_AVAILABLE:
            raise RuntimeError(_HOUDINI_UNAVAILABLE)

        description = resolve_param(payload, "description")
        name = resolve_param(payload, "name")
        category = resolve_param(payload, "category")
        save_path = resolve_param(payload, "save_path")
        inputs = resolve_param_with_default(payload, "inputs", None) or []
        promoted_parms = resolve_param_with_default(payload, "promoted_parms", None) or []
        nodes = resolve_param_with_default(payload, "nodes", None) or []
        connections = resolve_param_with_default(payload, "connections", None) or []

        # Validate category
        if category not in _VALID_CATEGORIES:
            raise ValueError(
                f"'{category}' isn't a valid HDA category -- "
                f"use one of: {', '.join(sorted(_VALID_CATEGORIES))}"
            )

        from .main_thread import run_on_main, _SLOW_TIMEOUT

        def _on_main():
            # Map category to parent container path
            category_parents = {
                "Sop": "/obj",
                "Object": "/obj",
                "Driver": "/out",
                "Lop": "/stage",
                "Top": "/obj",
                "Dop": "/obj",
            }
            parent_path = category_parents.get(category, "/obj")
            parent_node = hou.node(parent_path)
            if parent_node is None:
                raise ValueError(
                    f"Couldn't find parent context at {parent_path} -- "
                    "the scene may not have this context available"
                )

            from ..core.created_nodes import CreatedNodes, warn_partial
            converting = False
            try:
                with hou.undos.group("synapse_hda_package"), CreatedNodes() as own:
                    # Step 1: Create a temporary container and subnet
                    if category == "Sop":
                        container = parent_node.createNode("geo", f"temp_{name}")
                        own(container)
                        subnet = container.createNode("subnet", name)
                    else:
                        subnet = parent_node.createNode("subnet", name)
                        own(subnet)
                        container = None

                    # Step 1b: Build internal network from nodes spec
                    created_nodes = {}
                    parms_missed = []
                    for node_spec in nodes:
                        node_type = node_spec.get("type", "")
                        node_name = node_spec.get("name", "")
                        node_parms = node_spec.get("parms", {})
                        if not node_type:
                            continue
                        try:
                            internal = subnet.createNode(node_type, node_name or None)
                            if internal is None:
                                raise ValueError(
                                    f"Couldn't create node of type '{node_type}' -- "
                                    "check that this node type exists in the current context"
                                )
                            for pk, pv in node_parms.items():
                                p = internal.parm(pk)
                                if p is not None:
                                    p.set(pv)
                                else:
                                    parms_missed.append(f"{internal.name()}.{pk}")
                            created_nodes[internal.name()] = internal
                        except hou.OperationFailed as e:
                            raise ValueError(
                                f"Couldn't create node of type '{node_type}' -- {e}"
                            )

                    # Step 1c: Wire connections
                    for conn in connections:
                        if len(conn) < 3:
                            continue
                        src_name, dst_name, dst_input = conn[0], conn[1], int(conn[2])
                        if src_name.startswith("__input"):
                            idx = int(src_name.replace("__input", ""))
                            indirect = subnet.indirectInputs()
                            if idx < len(indirect):
                                src_node = indirect[idx]
                            else:
                                continue
                        else:
                            src_node = created_nodes.get(src_name)
                        dst_node = created_nodes.get(dst_name)
                        if src_node is not None and dst_node is not None:
                            dst_node.setInput(dst_input, src_node)

                    # Set flags on last created node
                    if created_nodes:
                        last_node = list(created_nodes.values())[-1]
                        try:
                            last_node.setDisplayFlag(True)
                            last_node.setRenderFlag(True)
                        except AttributeError:
                            pass  # Not all contexts support render flag

                    arrange_children(subnet)

                    # Configure inputs
                    num_inputs = len(inputs) if inputs else 1
                    max_inputs = max(num_inputs, 1)

                    # Step 2: Create the HDA from the subnet
                    label = name.replace("_", " ").title()
                    # The host can change a definition or write the file before it raises.
                    converting = True
                    own.release()
                    hda_node = subnet.createDigitalAsset(
                        name=name,
                        hda_file_name=save_path,
                        description=label,
                        min_num_inputs=0,
                        max_num_inputs=max_inputs,
                    )

                    # Set metadata
                    definition = hda_node.type().definition()
                    if definition is not None:
                        definition.setVersion("1.0.0")
                        definition.setComment(description)
                        try:
                            definition.setExtraInfo(
                                f"author=synapse;version=1.0.0;"
                                f"created={time.strftime('%Y-%m-%d %H:%M:%S')};"
                                f"description={description[:200]}"
                            )
                        except Exception:
                            pass

                    # Install the HDA
                    hou.hda.installFile(save_path)

                    # Step 3: Promote parameters
                    promoted_count = 0
                    if promoted_parms and definition is not None:
                        ptg = definition.parmTemplateGroup()

                        for parm_spec in promoted_parms:
                            node_name = parm_spec.get("node", "")
                            parm_name_val = parm_spec.get("parm", "")
                            parm_label = parm_spec.get("label", "")

                            if not node_name or not parm_name_val:
                                continue

                            internal = hda_node.node(node_name)
                            if internal is None:
                                continue

                            src_parm = internal.parm(parm_name_val)
                            if src_parm is None:
                                continue

                            src_template = src_parm.parmTemplate()
                            promoted_name = f"{node_name}_{parm_name_val}"
                            promo_template = src_template.clone()
                            promo_template.setName(promoted_name)
                            promo_template.setLabel(
                                parm_label or src_template.label()
                            )

                            # Remove existing to avoid duplicates
                            existing = ptg.find(promoted_name)
                            if existing is not None:
                                ptg.remove(promoted_name)

                            ptg.append(promo_template)
                            promoted_count += 1

                        definition.setParmTemplateGroup(ptg)

                    # Step 4: Set help
                    if definition is not None:
                        help_lines = [
                            f"= {label} =",
                            "",
                            description,
                            "",
                        ]
                        if inputs:
                            help_lines.append("@inputs")
                            help_lines.append("")
                            for i, inp_desc in enumerate(inputs):
                                help_lines.append(f"Input {i + 1}:")
                                help_lines.append(f"    {inp_desc}")
                            help_lines.append("")

                        definition.addSection(
                            "HelpText", "\n".join(help_lines)
                        )

                    # Step 5: Validation
                    warnings = []
                    if parms_missed:
                        warnings.append(
                            "Couldn't find these parameters, so they weren't set: "
                            + ", ".join(parms_missed)
                        )

                    # Force cook and capture errors
                    try:
                        hda_node.cook(force=True)
                    except Exception as cook_exc:
                        warnings.append(f"Cook warning: {cook_exc}")

                    # Verify promoted parm references
                    if promoted_parms and definition is not None:
                        for parm_spec in promoted_parms:
                            node_name_val = parm_spec.get("node", "")
                            parm_name_val = parm_spec.get("parm", "")
                            if not node_name_val:
                                continue
                            # Check internal node exists
                            ref_node = hda_node.node(node_name_val)
                            if ref_node is None:
                                warnings.append(
                                    f"Promoted parm references '{node_name_val}' "
                                    "but that node doesn't exist inside the HDA"
                                )
                            elif parm_name_val:
                                ref_parm = ref_node.parm(parm_name_val)
                                if ref_parm is None:
                                    warnings.append(
                                        f"Promoted parm references '{parm_name_val}' "
                                        f"on '{node_name_val}' but that parameter "
                                        "doesn't exist"
                                    )

                    return {
                        "status": "ok",
                        "hda_path": hda_node.path(),
                        "operator_type": f"{category}/{name}",
                        "promoted_count": promoted_count,
                        "node_count": len(created_nodes),
                        "parms_missed": parms_missed,
                        "save_path": save_path,
                        "warnings": warnings,
                    }
            except Exception as exc:
                detail = (f"Inspect the HDA file {save_path} and installed definition."
                          if converting else "")
                warn_partial(exc, detail)
                raise

        return run_on_main(_on_main, timeout=_SLOW_TIMEOUT, label="hda:_handle_hda_package")

    def _handle_hda_list(self, payload: Dict) -> Dict:
        """List all Synapse-authored HDAs currently loaded in Houdini.

        Scans hou.hda.loadedFiles() and filters for HDAs with
        'author=synapse' in their extraInfo. Read-only, no scene mutation.

        Payload:
            (no required parameters)
        """
        if not HOU_AVAILABLE:
            raise RuntimeError(_HOUDINI_UNAVAILABLE)

        from .main_thread import run_on_main

        def _on_main():
            results = []
            for hda_file in hou.hda.loadedFiles():
                try:
                    definitions = hou.hda.definitionsInFile(hda_file)
                except Exception:
                    continue
                for defn in definitions:
                    extra = ""
                    try:
                        extra = defn.extraInfo() or ""
                    except Exception:
                        continue
                    if "author=synapse" not in extra:
                        continue
                    # Parse metadata from extraInfo
                    meta = {}
                    for part in extra.split(";"):
                        if "=" in part:
                            k, v = part.split("=", 1)
                            meta[k.strip()] = v.strip()
                    entry = {
                        "name": defn.nodeTypeName(),
                        "label": defn.description(),
                        "version": meta.get("version", ""),
                        "category": defn.nodeTypeCategory().name()
                                    if defn.nodeTypeCategory() else "",
                        "file_path": hda_file,
                        "created": meta.get("created", ""),
                    }
                    results.append(entry)
            return {
                "status": "ok",
                "hdas": sorted(results, key=lambda x: x["name"]),
                "count": len(results),
            }

        return run_on_main(_on_main, label="hda:_handle_hda_list")
