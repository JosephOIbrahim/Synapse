"""
Synapse Recipe Registry -- Scene Recipes

Auto-extracted from the monolith recipes.py.
"""

from .base import Recipe, RecipeStep
from ...core.gates import GateLevel


def register_scene_recipes(registry):
    """Register scene recipes into the given registry."""

    # --- Scatter & Copy ---
    registry.register(Recipe(
        name="scatter_copy",
        description="Scatter source points onto target geometry using copy-to-points",
        triggers=[
            r"^scatter\s+(?P<source>[\w\-./]+)\s+(?:on(?:to)?|over)\s+(?P<target>[\w\-./]+)$",
        ],
        parameters=["source", "target"],
        gate_level=GateLevel.REVIEW,
        category="geometry",
        steps=[
            RecipeStep(
                action="create_node",
                payload_template={
                    "type": "scatter",
                    "name": "scatter1",
                    "parent": "{target}",
                },
                gate_level=GateLevel.REVIEW,
            ),
            RecipeStep(
                action="create_node",
                payload_template={
                    "type": "copytopoints",
                    "name": "copytopoints1",
                    "parent": "{target}",
                },
                gate_level=GateLevel.REVIEW,
            ),
            RecipeStep(
                action="connect_nodes",
                payload_template={
                    "source": "{source}",
                    "target": "{target}/copytopoints1",
                },
                gate_level=GateLevel.REVIEW,
            ),
        ],
    ))

    # --- Solaris Scatter Instances (set-dressing) ---
    # Closes the missing Solaris set-dressing capability. Builds a prototype
    # component asset, brings SOP-scattered points into Solaris via sopimport
    # (Solaris has NO native scatter LOP -- scatter is SOP-side then imported),
    # merges the two stages, and authors a PointInstancer that scatters the
    # prototype across the points.
    #
    # Verified-live on Houdini 21.0.671:
    #   * LOP types used are all real: componentgeometry, componentoutput,
    #     sopimport, merge (fact C). NO native Solaris scatter LOP exists.
    #   * The PointInstancer is authored via create_usd_prim + set_usd_attribute
    #     using RAW USD schema names (protoIndices, positions) -- never the
    #     punycode (xn__) parm spellings. set_usd_attribute calls
    #     prim.GetAttribute(name).Set under an `if attr:` guard, so a punycode
    #     name would SILENTLY NO-OP; raw schema names are stable across
    #     Houdini/USD builds (fact A) -> H22-safe.
    #   * componentoutput already publishes its root prim as kind=component by
    #     design, so the prototype's component kind needs no separate modify;
    #     the set-dressing root is marked kind=assembly via modify_usd_prim.
    #
    # KNOWN GAP (recorded, not guessed): a PointInstancer's `prototypes` is a
    # USD *relationship*, not an attribute -- set_usd_attribute cannot author it
    # (GetAttribute returns invalid -> the `if attr:` no-op). Binding the
    # prototype + writing the real per-point positions/protoIndices arrays is a
    # follow-up (execute_python with CreateRelationship/Vt arrays, or wiring the
    # `copytopoints` LOP — the H22 canonical rename of the H21 `instancer` LOP
    # (W.3, whats-new 22/solaris.txt L143; emit canonical, never the opalias)).
    # This template seeds a single-instance placeholder.
    #
    # H22.0.368 re-verification (W.3 probe 2026-07-16): every create_node type
    # this recipe emits (componentgeometry, componentoutput, sopimport, merge)
    # still resolves via hou.nodeType(lop, name); the raw-USD-schema authoring
    # path is unchanged. The renamed set-dressing LOPs are pinned in
    # tests/test_setdressing_recipe.py + tests/test_h22_setdressing_live.py.
    registry.register(Recipe(
        name="solaris_scatter_instances",
        description=(
            "Solaris set-dressing: build a prototype component asset, import "
            "SOP-scattered points into Solaris (no native scatter LOP), merge "
            "the stages, then author a PointInstancer that scatters the "
            "prototype across the points. USD attributes use RAW schema names "
            "(protoIndices/positions), never punycode. Intended parent: /stage."
        ),
        triggers=[
            r"^(?:solaris\s+)?set[\s\-]?dress(?:ing)?(?:\s+(?:at|in|under|on)\s+(?P<parent>.+))?$",
            r"^(?:scatter|instance)\s+(?:instances?|prototypes?|assets?)(?:\s+(?:on|onto|across|over|in|at|under)\s+(?P<parent>.+))?$",
            r"^(?:set up|setup|create|build)\s+(?:a\s+)?(?:point\s*)?instancer(?:\s+(?:at|in|under)\s+(?P<parent>.+))?$",
        ],
        parameters=["parent"],
        gate_level=GateLevel.REVIEW,
        category="set_dressing",
        steps=[
            # 1. Prototype component asset: componentgeometry -> componentoutput.
            RecipeStep(
                action="create_node",
                payload_template={
                    "type": "componentgeometry",
                    "name": "prototype_geo",
                    "parent": "{parent}",
                },
                gate_level=GateLevel.REVIEW,
            ),
            RecipeStep(
                action="create_node",
                payload_template={
                    "type": "componentoutput",
                    "name": "prototype",
                    "parent": "{parent}",
                },
                gate_level=GateLevel.REVIEW,
            ),
            RecipeStep(
                action="connect_nodes",
                payload_template={
                    "source": "{parent}/prototype_geo",
                    "target": "{parent}/prototype",
                },
                gate_level=GateLevel.REVIEW,
            ),
            # 2. Scatter source: SOP scatter brought into Solaris via sopimport.
            RecipeStep(
                action="create_node",
                payload_template={
                    "type": "sopimport",
                    "name": "scatter_points",
                    "parent": "{parent}",
                },
                gate_level=GateLevel.REVIEW,
            ),
            # 3. Merge prototype + scatter-point stages.
            RecipeStep(
                action="create_node",
                payload_template={
                    "type": "merge",
                    "name": "set_dressing_merge",
                    "parent": "{parent}",
                },
                gate_level=GateLevel.REVIEW,
            ),
            RecipeStep(
                action="connect_nodes",
                payload_template={
                    "source": "{parent}/prototype",
                    "target": "{parent}/set_dressing_merge",
                    "target_input": 0,
                },
                gate_level=GateLevel.REVIEW,
            ),
            RecipeStep(
                action="connect_nodes",
                payload_template={
                    "source": "{parent}/scatter_points",
                    "target": "{parent}/set_dressing_merge",
                    "target_input": 1,
                },
                gate_level=GateLevel.REVIEW,
            ),
            # 4. Set-dressing assembly root (kind=assembly), authored on the
            #    merged stage.
            RecipeStep(
                action="create_usd_prim",
                payload_template={
                    "node": "{parent}/set_dressing_merge",
                    "prim_path": "/set_dressing",
                    "prim_type": "Xform",
                },
                gate_level=GateLevel.REVIEW,
                output_var="root",
            ),
            RecipeStep(
                action="modify_usd_prim",
                payload_template={
                    "node": "$root.created_node",
                    "prim_path": "/set_dressing",
                    "kind": "assembly",
                },
                gate_level=GateLevel.REVIEW,
                output_var="asm",
            ),
            # 5. PointInstancer authored with RAW USD schema names.
            RecipeStep(
                action="create_usd_prim",
                payload_template={
                    "node": "$asm.created_node",
                    "prim_path": "/set_dressing/instancer",
                    "prim_type": "PointInstancer",
                },
                gate_level=GateLevel.REVIEW,
                output_var="inst",
            ),
            RecipeStep(
                action="set_usd_attribute",
                payload_template={
                    "node": "$inst.created_node",
                    "prim_path": "/set_dressing/instancer",
                    "usd_attribute": "protoIndices",
                    "value": [0],
                },
                gate_level=GateLevel.REVIEW,
                output_var="pi",
            ),
            RecipeStep(
                action="set_usd_attribute",
                payload_template={
                    "node": "$pi.created_node",
                    "prim_path": "/set_dressing/instancer",
                    "usd_attribute": "positions",
                    "value": [[0.0, 0.0, 0.0]],
                },
                gate_level=GateLevel.REVIEW,
            ),
        ],
    ))

    # --- Null Controller ---
    registry.register(Recipe(
        name="null_controller",
        description="Create a null node as a controller with display flag",
        triggers=[
            r"^create\s+(?:a\s+)?(?:null\s+)?controller(?:\s+(?:at|in|under)\s+(?P<parent>.+))?$",
        ],
        parameters=["parent"],
        gate_level=GateLevel.REVIEW,
        category="utility",
        steps=[
            RecipeStep(
                action="create_node",
                payload_template={
                    "type": "null",
                    "name": "controller",
                    "parent": "{parent}",
                },
                gate_level=GateLevel.REVIEW,
            ),
            RecipeStep(
                action="set_parm",
                payload_template={
                    "node": "{parent}/controller",
                    "parm": "controltype",
                    "value": 1,
                },
                gate_level=GateLevel.REVIEW,
            ),
        ],
    ))

    # --- Color Correction Setup (COPs) ---
    registry.register(Recipe(
        name="color_correction_setup",
        description="Create a color correction chain (colorcorrect -> hsv saturation trim)",
        triggers=[
            r"^(?:set up|setup|create)\s+(?:a\s+)?color\s+correct(?:ion)?(?:\s+(?:chain|setup|stack))?(?:\s+(?:at|in|under)\s+(?P<parent>.+))?$",
        ],
        parameters=["parent"],
        gate_level=GateLevel.REVIEW,
        category="compositing",
        steps=[
            RecipeStep(
                action="create_node",
                payload_template={
                    "type": "colorcorrect",
                    "name": "color_correct1",
                    "parent": "{parent}",
                },
                gate_level=GateLevel.REVIEW,
            ),
            # CTO B6: the former grade type is in no H22.0.400 catalog category (Cop/Cop2/Sop);
            # the real saturation node is 'hsv' (Cop + Cop2, deprecated=false,
            # parm 'satscale'). 'colorcorrect' has no 'saturation' parm in
            # either category, so the trim moved onto the node that owns it.
            RecipeStep(
                action="create_node",
                payload_template={
                    "type": "hsv",
                    "name": "hsv1",
                    "parent": "{parent}",
                },
                gate_level=GateLevel.REVIEW,
            ),
            RecipeStep(
                action="set_parm",
                payload_template={
                    "node": "{parent}/hsv1",
                    "parm": "satscale",
                    "value": 1.0,
                },
                gate_level=GateLevel.REVIEW,
            ),
            RecipeStep(
                action="connect_nodes",
                payload_template={
                    "source": "{parent}/color_correct1",
                    "target": "{parent}/hsv1",
                },
                gate_level=GateLevel.REVIEW,
            ),
        ],
    ))

    # --- Camera Rig ---
    registry.register(Recipe(
        name="camera_rig",
        description="Create a camera with focal length and position",
        triggers=[
            r"^(?:set up|setup|create)\s+(?:a\s+)?camera(?:\s+(?:at|in)\s+(?P<parent>.+))?$",
            r"^(?:add)\s+(?:a\s+)?(?:render\s+)?camera(?:\s+(?:at|in)\s+(?P<parent>.+))?$",
        ],
        parameters=["parent"],
        gate_level=GateLevel.REVIEW,
        category="camera",
        steps=[
            # The node type depends on the parent: a LOP network takes the
            # LOP 'camera' (USD parm focalLength); /obj takes the Object
            # 'cam' (parm focal). A static type cannot serve both.
            RecipeStep(
                action="execute_python",
                payload_template={
                    "code": (
                        "import hou\n"
                        "parent = hou.node('{parent}') if '{parent}' else None\n"
                        "parent = parent or hou.node('/stage') or hou.node('/obj')\n"
                        "if parent.childTypeCategory().name() == 'Lop':\n"
                        "    cam = parent.createNode('camera', 'render_cam')\n"
                        "    cam.parm('focalLength').set(50)\n"
                        "else:\n"
                        "    cam = parent.createNode('cam', 'render_cam')\n"
                        "    cam.parm('focal').set(50)\n"
                        "result = {{'camera': cam.path()}}\n"
                    ),
                },
                gate_level=GateLevel.REVIEW,
                output_var="cam",
            ),
        ],
    ))

    # --- Material Quick Setup ---
    registry.register(Recipe(
        name="material_quick_setup",
        description="Create a MaterialX standard surface material and assign it",
        triggers=[
            r"^(?:set up|setup|create)\s+(?:a\s+)?(?:quick\s+)?material\s+(?:named?\s+)?(?P<name>\w+)$",
        ],
        parameters=["name"],
        gate_level=GateLevel.REVIEW,
        category="materials",
        steps=[
            RecipeStep(
                action="create_material",
                payload_template={
                    "name": "{name}",
                    "base_color": [0.8, 0.8, 0.8],
                    "roughness": 0.4,
                },
                gate_level=GateLevel.REVIEW,
                output_var="mat",
            ),
        ],
    ))

    # --- Terrain with Erosion ---
    registry.register(Recipe(
        name="terrain_environment",
        description=(
            "Create a heightfield terrain with noise shaping and "
            "hydraulic/thermal erosion for environment work."
        ),
        triggers=[
            r"^(?:set up|setup|create)\s+(?:a\s+)?terrain(?:\s+(?:at|in|under)\s+(?P<parent>.+))?$",
            r"^(?:set up|setup|create)\s+(?:a\s+)?heightfield(?:\s+terrain)?(?:\s+(?:at|in|under)\s+(?P<parent>.+))?$",
            r"^(?:add|build)\s+(?:a\s+)?(?:terrain|landscape|environment\s+ground)(?:\s+(?:at|in|under)\s+(?P<parent>.+))?$",
        ],
        parameters=["parent"],
        gate_level=GateLevel.REVIEW,
        category="environment",
        steps=[
            RecipeStep(
                action="execute_python",
                payload_template={
                    "code": (
                        "import hou\n"
                        "parent = hou.node('{parent}') or hou.node('/obj')\n"
                        "# Heightfield base\n"
                        "hf = parent.createNode('heightfield', 'terrain_base')\n"
                        "hf.parm('sizex').set(500)\n"
                        "hf.parm('sizey').set(500)\n"
                        "hf.parm('gridspacing').set(1.0)\n"
                        "# Noise for shape\n"
                        "noise = parent.createNode('heightfield_noise', "
                        "'terrain_noise')\n"
                        "noise.parm('height').set(80)\n"
                        "noise.parm('noisefreq').set(0.005)\n"
                        "noise.parm('octaves').set(6)\n"
                        "noise.setInput(0, hf, 0)\n"
                        "# Hydraulic erosion\n"
                        "erode = parent.createNode('heightfield_erode', "
                        "'erosion')\n"
                        "erode.parm('iterations').set(50)\n"
                        "erode.setInput(0, noise, 0)\n"
                        "# Output null\n"
                        "out = parent.createNode('null', 'TERRAIN_OUT')\n"
                        "out.setInput(0, erode, 0)\n"
                        "out.setDisplayFlag(True)\n"
                        "out.setRenderFlag(True)\n"
                        "parent.layoutChildren()\n"
                        "result = {{'node': out.path(), 'erosion': erode.path()}}\n"
                    ),
                },
                gate_level=GateLevel.REVIEW,
                output_var="terrain",
            ),
        ],
    ))

    # --- VEX Debug Wrangle ---
    registry.register(Recipe(
        name="vex_debug_wrangle",
        description=(
            "Debug a VEX wrangle node: inspect inputs, check for "
            "errors, read attribute state, and suggest fixes."
        ),
        triggers=[
            r"^(?:debug|diagnose|check|inspect)\s+(?:the\s+)?(?:vex|wrangle|attribwrangle)(?:\s+(?:on|at|node)?\s*(?P<node>.+))?$",
            r"^what(?:'s| is)\s+wrong\s+with\s+(?:the\s+)?(?:vex|wrangle)(?:\s+(?:on|at)?\s*(?P<node>.+))?$",
            r"^fix\s+(?:the\s+)?(?:vex|wrangle)\s+(?:on|at)\s+(?P<node>.+)$",
        ],
        parameters=["node"],
        gate_level=GateLevel.REVIEW,
        category="utility",
        steps=[
            RecipeStep(
                action="execute_python",
                payload_template={
                    "code": (
                        "import hou\n"
                        "import json\n"
                        "node_path = '{node}'.strip()\n"
                        "# Find wrangle node\n"
                        "node = None\n"
                        "if node_path:\n"
                        "    node = hou.node(node_path)\n"
                        "if node is None:\n"
                        "    # Try to find selected wrangle\n"
                        "    sel = hou.selectedNodes()\n"
                        "    for s in sel:\n"
                        "        if 'wrangle' in s.type().name():\n"
                        "            node = s\n"
                        "            break\n"
                        "if node is None:\n"
                        "    result = {{'error': 'No wrangle node found "
                        "-- select one or provide a path'}}\n"
                        "else:\n"
                        "    info = {{'node': node.path(), "
                        "'type': node.type().name()}}\n"
                        "    # Get snippet\n"
                        "    snip_parm = node.parm('snippet') or "
                        "node.parm('code')\n"
                        "    if snip_parm:\n"
                        "        info['snippet'] = snip_parm.eval()\n"
                        "    # Get run-over class\n"
                        "    class_parm = node.parm('class')\n"
                        "    if class_parm:\n"
                        "        class_map = {{0: 'Detail', 1: 'Primitives', "
                        "2: 'Points', 3: 'Vertices', 4: 'Numbers'}}\n"
                        "        info['run_over'] = class_map.get("
                        "class_parm.eval(), 'unknown')\n"
                        "    # Check errors\n"
                        "    try:\n"
                        "        errs = node.errors()\n"
                        "        if errs:\n"
                        "            info['errors'] = list(errs)\n"
                        "    except Exception:\n"
                        "        pass\n"
                        "    try:\n"
                        "        warns = node.warnings()\n"
                        "        if warns:\n"
                        "            info['warnings'] = list(warns)\n"
                        "    except Exception:\n"
                        "        pass\n"
                        "    # Input geometry info\n"
                        "    inputs = []\n"
                        "    for i in range(4):\n"
                        "        inp = node.input(i)\n"
                        "        if inp:\n"
                        "            geo = inp.geometry()\n"
                        "            if geo:\n"
                        "                attrs = [a.name() for a in "
                        "geo.pointAttribs()]\n"
                        "                inputs.append({{'index': i, "
                        "'node': inp.path(), 'points': "
                        "len(geo.points()), 'attributes': attrs}})\n"
                        "    info['inputs'] = inputs\n"
                        "    result = info\n"
                    ),
                },
                gate_level=GateLevel.REVIEW,
                output_var="debug",
            ),
        ],
    ))

    # --- Material Assign ---
    registry.register(Recipe(
        name="material_assign",
        description=(
            "Assign a material to geometry prims on the USD stage."
        ),
        triggers=[
            r"^assign\s+(?:material\s+)?(?P<material>[\w/]+)\s+to\s+(?P<target>.+)$",
            r"^(?:bind|apply)\s+material\s+(?P<material>[\w/]+)\s+(?:to|on)\s+(?P<target>.+)$",
        ],
        parameters=["material", "target"],
        gate_level=GateLevel.REVIEW,
        category="materials",
        steps=[
            RecipeStep(
                action="assign_material",
                payload_template={
                    "material_path": "{material}",
                    "prim_pattern": "{target}",
                },
                gate_level=GateLevel.REVIEW,
            ),
        ],
    ))

    # --- VEX Noise Deformer ---
    registry.register(Recipe(
        name="vex_noise_deformer",
        description=(
            "Create a wrangle that deforms geometry with layered "
            "noise displacement along normals. Standard fBm pattern."
        ),
        triggers=[
            r"^(?:create|make|add)\s+(?:a\s+)?noise\s+(?:deform(?:er|ation)?|displacement)(?:\s+(?:on|to|at|in)\s+(?P<parent>.+))?$",
            r"^(?:create|make|add)\s+(?:a\s+)?(?:vex\s+)?(?:fbm|fractal)\s+(?:noise|deform)(?:\s+(?:on|to|at|in)\s+(?P<parent>.+))?$",
        ],
        parameters=["parent"],
        gate_level=GateLevel.REVIEW,
        category="geometry",
        steps=[
            RecipeStep(
                action="execute_python",
                payload_template={
                    "code": (
                        "import hou\n"  # noqa: E501
                        "parent_path = '{parent}'.strip()\n"
                        "parent = hou.node(parent_path) if parent_path "
                        "else None\n"
                        "if parent is None:\n"
                        "    sel = hou.selectedNodes()\n"
                        "    if sel:\n"
                        "        parent = sel[0].parent() if "
                        "sel[0].type().category() == "
                        "hou.sopNodeTypeCategory() else sel[0]\n"
                        "    else:\n"
                        "        parent = hou.node('/obj').createNode("
                        "'geo', 'noise_deform')\n"
                        "        parent.moveToGoodPosition()\n"
                        "wrangle = parent.createNode('attribwrangle', "
                        "'noise_deform')\n"
                        "wrangle.parm('snippet').set("
                        "'// fBm Noise Displacement\\n"
                        "float n = 0;\\n"
                        "float amp = chf(\"amplitude\");\\n"
                        "float freq = chf(\"frequency\");\\n"
                        "int octaves = chi(\"octaves\");\\n"
                        "float a = 1.0;\\n"
                        "float f = freq;\\n"
                        "for (int i = 0; i < octaves; i++) {{\\n"
                        "    n += snoise(@P * f + @Time * "
                        "chf(\"speed\")) * a;\\n"
                        "    f *= 2.0;\\n"
                        "    a *= 0.5;\\n"
                        "}}\\n"
                        "@P += @N * n * amp;\\n')\n"
                        "# Create channel references\n"
                        "ptg = wrangle.parmTemplateGroup()\n"
                        "ptg.append(hou.FloatParmTemplate("
                        "'amplitude', 'Amplitude', 1, "
                        "default_value=(0.5,)))\n"
                        "ptg.append(hou.FloatParmTemplate("
                        "'frequency', 'Frequency', 1, "
                        "default_value=(2.0,)))\n"
                        "ptg.append(hou.IntParmTemplate("
                        "'octaves', 'Octaves', 1, "
                        "default_value=(4,), min=1, max=8))\n"
                        "ptg.append(hou.FloatParmTemplate("
                        "'speed', 'Animation Speed', 1, "
                        "default_value=(0.5,)))\n"
                        "wrangle.setParmTemplateGroup(ptg)\n"
                        "# Wire to last selected or first input\n"
                        "sel = hou.selectedNodes()\n"
                        "if sel and sel[0].parent() == parent:\n"
                        "    wrangle.setInput(0, sel[0])\n"
                        "wrangle.setDisplayFlag(True)\n"
                        "wrangle.setRenderFlag(True)\n"
                        "wrangle.moveToGoodPosition()\n"
                        "result = {{'node': wrangle.path()}}\n"
                    ),
                },
                gate_level=GateLevel.REVIEW,
                output_var="deformer",
            ),
        ],
    ))

    # --- Verify Installation ---
    registry.register(Recipe(
        name="verify_installation",
        description=(
            "Compare source and deployed file checksums to "
            "detect installation drift"
        ),
        triggers=[
            r"^verify\s+(?:install(?:ation)?|deployment|sync)",
            r"^check\s+(?:install|drift|sync)",
        ],
        parameters=[],
        gate_level=GateLevel.INFORM,
        category="utility",
        steps=[
            RecipeStep(
                action="execute_python",
                payload_template={
                    "code": (
                        "import os\n"
                        "import hashlib\n"
                        "import json\n"
                        "import hou\n"
                        "\n"
                        "def _file_hash(path):\n"
                        "    try:\n"
                        "        with open(path, 'rb') as f:\n"
                        "            return hashlib.sha256(f.read()).hexdigest()\n"
                        "    except (OSError, IOError):\n"
                        "        return None\n"
                        "\n"
                        "home = os.path.expanduser('~')\n"
                        "source_dir = os.path.join(home, '.synapse', 'houdini')\n"
                        "deploy_dir = hou.homeHoudiniDirectory()\n"
                        "\n"
                        "file_map = {\n"
                        "    'python_panels/synapse_panel.pypanel': "
                        "'python_panels/synapse_panel.pypanel',\n"
                        "    'toolbar/synapse.shelf': "
                        "'toolbar/synapse.shelf',\n"
                        "    'scripts/python/synapse_shelf.py': "
                        "'scripts/python/synapse_shelf.py',\n"
                        "}\n"
                        "\n"
                        "drift = []\n"
                        "missing = []\n"
                        "synced = []\n"
                        "\n"
                        "for src_rel, dst_rel in sorted(file_map.items()):\n"
                        "    src_path = os.path.join(source_dir, src_rel)\n"
                        "    dst_path = os.path.join(deploy_dir, dst_rel)\n"
                        "    src_hash = _file_hash(src_path)\n"
                        "    dst_hash = _file_hash(dst_path)\n"
                        "    if src_hash is None:\n"
                        "        missing.append({'file': src_rel, "
                        "'issue': 'source missing'})\n"
                        "    elif dst_hash is None:\n"
                        "        missing.append({'file': dst_rel, "
                        "'issue': 'not deployed'})\n"
                        "    elif src_hash != dst_hash:\n"
                        "        drift.append({'file': src_rel, "
                        "'source_hash': src_hash[:12], "
                        "'deployed_hash': dst_hash[:12]})\n"
                        "    else:\n"
                        "        synced.append(src_rel)\n"
                        "\n"
                        "result = json.dumps({'synced': len(synced), "
                        "'drift': drift, 'missing': missing"
                        "}, sort_keys=True)\n"
                        "if drift:\n"
                        "    result = json.dumps({'synced': len(synced), "
                        "'drift': drift, 'missing': missing, "
                        "'suggestion': "
                        "'Run: python ~/.synapse/install.py --verify'"
                        "}, sort_keys=True)\n"
                        "print(result)\n"
                    ),
                },
                gate_level=GateLevel.INFORM,
            ),
        ],
    ))


