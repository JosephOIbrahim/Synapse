# MCP Tools Reference

SYNAPSE registers **143 tools**. This page is made from the tool registry
(`python/synapse/mcp/_tool_registry.py`). Do not edit it by hand: run
`python scripts/generate_tools_doc.py`.

Registered does not mean offered. The panel's model is refused some of these, and a
small local model gets a short list. See [Current limits](status.md). Descriptions are
cut to fit; `tools/list` gives the full text and input schemas. How to connect:
[`docs/mcp/SETUP.md`](mcp/SETUP.md).

| Prefix | Tools | What is in it |
|---|---|---|
| `houdini_` | 42 | scene, nodes, parameters, code, USD and Solaris, materials, HDAs, render |
| `synapse_` | 61 | memory, inspection, building, caches, render jobs, health |
| `cops_` | 21 | networks, solvers, textures, stylize, AOV comp, MaterialX |
| `tops_` | 19 | cooking, wedges, work items, schedulers |

## Houdini

**42 tools.**

| Tool | Description |
|---|---|
| `houdini_assign_material` | Assign a material to geometry prims. |
| `houdini_capture_viewport` | Capture the Houdini viewport as an image. |
| `houdini_configure_light_linking` | Configure light linking between lights and geometry via USD collections. Control which geometry a light illuminates or casts shadows on. |
| `houdini_connect_nodes` | Connect the output of one node to the input of another. |
| `houdini_create_material` | Create a material with a shader in the LOP network. |
| `houdini_create_node` | Create a new node in Houdini. Returns the path of the created node. |
| `houdini_create_point_instancer` | Author a UsdGeom.PointInstancer: scatter prototype prims across positions. |
| `houdini_create_textured_material` | Create a production MaterialX material with texture file inputs. |
| `houdini_create_usd_prim` | Create a USD prim on the stage. |
| `houdini_delete_node` | Delete a node in Houdini by its path. |
| `houdini_dive` | Follow one value or one node through the scene, with proof for each step. |
| `houdini_execute_python` | Execute Python code in Houdini's runtime environment. ONE mutation per call. Grouped for manual Undo. Inspect partial work after a failure. |
| `houdini_execute_vex` | Execute VEX code by creating an Attribute Wrangle node. |
| `houdini_get_parm` | Read a parameter value from a Houdini node. |
| `houdini_get_selection` | Get the currently selected nodes in Houdini. |
| `houdini_get_usd_attribute` | Read a USD attribute value from a prim on the stage. |
| `houdini_hda_create` | Convert a subnet into a Houdini Digital Asset (HDA). Sets metadata (author, version), installs the .hda file. |
| `houdini_hda_list` | List all Synapse-authored HDAs currently loaded in Houdini. Scans loaded HDA files for definitions with author=synapse metadata. |
| `houdini_hda_package` | High-level HDA orchestrator: create subnet, convert to HDA, promote parameters, set help in one call. |
| `houdini_hda_promote_parm` | Promote an internal node parameter to the HDA's top-level interface. Idempotent -- re-promoting updates rather than duplicates. |
| `houdini_hda_set_help` | Set help documentation on an HDA. Generates Houdini wiki markup from structured inputs: summary, description, per-parameter help, and tips. |
| `houdini_layout_network` | Organize explicitly named existing nodes without rebuilding, renaming, changing parameters, rewiring or changing output flags. |
| `houdini_manage_collection` | Manage USD collections on a prim for light linking, material assignment, and grouping. |
| `houdini_manage_variant_set` | Manage USD variant sets on a prim: list, create, or select variants. |
| `houdini_modify_usd_prim` | Modify USD prim metadata: kind, purpose, active state, or instanceable flag. |
| `houdini_network_explain` | Walk a Houdini node network and produce a structured explanation: data flow order, detected workflow patterns (scatter, terrain,… |
| `houdini_query_prims` | Query USD stage prims with filtering by type, purpose, and name pattern. Returns matching prims with their paths, types, and metadata. |
| `houdini_read_material` | Read what material is assigned to a prim and its shader settings. |
| `houdini_redo` | Unavailable. This tool always refuses. Use Houdini's own Redo after checking the next history step. |
| `houdini_reference_usd` | Import a USD file into the stage via reference, payload, or sublayer. Payload mode uses deferred loading for heavy assets. |
| `houdini_render` | Render a frame using Karma XPU, Karma CPU, Mantra, or any ROP node. An explicit frame renders AND polls at that frame, not the playhead. |
| `houdini_render_settings` | Read and optionally modify render settings on a ROP or Karma node. |
| `houdini_scene_info` | Get current Houdini scene info: HIP file path, current frame, FPS, and frame range. |
| `houdini_set_keyframe` | Set a keyframe on a node parameter at a specific frame. |
| `houdini_set_parm` | Set a parameter value on a Houdini node. |
| `houdini_set_payload_loadstate` | Control USD payload load state and prim activation. Load/unload a payload by prim path and/or toggle the prim's active flag. |
| `houdini_set_usd_attribute` | Set a USD attribute on a prim. |
| `houdini_set_usd_primvar` | Author a UsdGeom primvar on a prim via UsdGeomPrimvarsAPI -- carries an interpolation token (constant/uniform/vertex/varying/faceVarying)… |
| `houdini_shot_render_ready` | Composite orchestrator: get a shot render-ready in one call. |
| `houdini_stage_info` | Get USD stage information: prim list and types. |
| `houdini_undo` | Unavailable. This tool always refuses. Use Houdini's own Undo after checking the next history step. |
| `houdini_wedge` | Run a TOPs/PDG wedge to explore parameter variations. |

## SYNAPSE

**61 tools.**

| Tool | Description |
|---|---|
| `synapse_add_explode_control` | Add an explode control to an APEX rig. |
| `synapse_add_memory` | Add a memory entry to the project. |
| `synapse_assess_cache` | Read-only resource-aware cache advisor (Phase 1). |
| `synapse_assess_render_ready` | Render-readiness report for a LOP stage (camera, products, settings). Read-only. |
| `synapse_autonomous_render` | Start an autonomous render loop: plan the render from intent, validate the scene, execute via TOPS, evaluate quality, and re-render if… |
| `synapse_batch` | Execute multiple Synapse commands in a single round-trip. |
| `synapse_configure_render_passes` | Configure render passes (AOVs) for Karma. Creates RenderVar prims for compositing. |
| `synapse_context` | Get project context from Synapse memory. |
| `synapse_decide` | Record a decision with reasoning. Use scope=project for a shared project decision; scope=scene (default) records a shot-tier decision. |
| `synapse_doctor` | Run SYNAPSE install/ops diagnostics: log file, telemetry freshness, encryption-key fingerprint, symbol-table build stamp, bridge endpoint. |
| `synapse_emergency_halt` | Emergency halt: cancel PDG graph contexts under /obj and capture a session report. |
| `synapse_farm_cancel` | Request cancellation of one identified detached render job. |
| `synapse_farm_capabilities` | Read render profiles and measured availability. This does not install or configure a farm. |
| `synapse_farm_inspect` | Read the saved HIP, selected/displayed Solaris output and frame range without cooking. |
| `synapse_farm_job` | Refresh one render job from execution evidence. Complete requires every expected image to be decoded and verified. |
| `synapse_farm_jobs` | List durable local render history. Opening history never submits or resumes work. |
| `synapse_farm_prepare` | Prepare an immutable saved-scene package in a detached Houdini process. Does not render. |
| `synapse_farm_submit` | Submit exactly one prepared revision for detached TOPs rendering. Requires the digest returned by preparation. |
| `synapse_health` | Get bridge health: liveness, hou availability, protocol version, plus write_plane (ok \| degraded \| unknown) — whether the memory/report… |
| `synapse_insert_cache` | Insert and wire a File Cache SOP at the boundary recommended by synapse_assess_cache (Phase 2 insertion, undoable). |
| `synapse_inspect_node` | Deep-dive into a single node: all parameters, expressions, code, geometry, HDA info. |
| `synapse_inspect_scene` | Bird's-eye scene overview: node tree, context breakdown, warnings, sticky notes. |
| `synapse_inspect_selection` | Read-only selection topology: exact wire ports, boundary connections, limits and node identities. |
| `synapse_instantiate_graph` | Instantiate a VALIDATED graph proposal (parked by synapse_propose_graph) into the live scene. |
| `synapse_knowledge_lookup` | Look up Houdini knowledge: parameter names, node types, workflow guides. |
| `synapse_light_by_role` | Light a subject by role in one step. |
| `synapse_list_recipes` | List all available recipes with names, descriptions, and trigger patterns. |
| `synapse_live_metrics` | Get live metrics snapshot: scene health, routing, resilience, sessions. Pass history_count > 0 for historical snapshots. |
| `synapse_matlib_bind` | Bind a USD material to prim targets in a LOP stage. |
| `synapse_memory_query` | Query scene or project memory. |
| `synapse_memory_status` | Get memory system status: evolution stage, file sizes, session count. |
| `synapse_memory_write` | Write a memory entry to scene or project memory. |
| `synapse_metrics` | Get Synapse metrics in Prometheus text format. |
| `synapse_ping` | Check if Houdini/Synapse is connected and responding. |
| `synapse_project_setup` | Call this FIRST in every session. Returns project memory, scene memory, agent state, and evolution stage. Without this, you have no context. |
| `synapse_propose_graph` | Validate a declarative graph proposal against the LIVE Houdini runtime and park it (if VALID) for later instantiation by… |
| `synapse_recall` | Look up the stored reason for a past decision. Call it first when the artist asks why something was added, changed or chosen. |
| `synapse_render_farm_cancel` | Request cancellation of the running render-farm sequence and/or autonomous render loop. |
| `synapse_render_farm_status` | Check progress of a running render farm job: running state, scene tags, current frame. |
| `synapse_render_processes` | List background render processes (hscript rps), with Karma/husk rows resolved back to the usdrender_rop that spawned them. |
| `synapse_render_progressively` | Progressive multi-pass render, validating each pass before proceeding. |
| `synapse_render_sequence` | Render frames with per-frame validation, automatic issue diagnosis, and self-improving fixes. |
| `synapse_render_stop` | Stop ONE in-flight BACKGROUND render (hscript rkill). |
| `synapse_router_stats` | Get tier cascade routing statistics. |
| `synapse_safe_render` | Render with pre-flight validation. Checks camera, materials, and output path before rendering. |
| `synapse_search` | Search project memory for relevant entries. |
| `synapse_sim_cache` | Cache one File Cache SOP. estimate: frames, size if known, folder; writes nothing. |
| `synapse_sleep_pass` | Run Moneta consolidation/decay (the Moneta memory backend). DESTRUCTIVE: permanently prunes unprotected memories; gated APPROVE. |
| `synapse_solaris_assemble_chain` | Auto-wire unwired LOP nodes in /stage into the canonical Solaris chain. |
| `synapse_solaris_build_graph` | Build a Solaris LOP network with arbitrary topology: merge nodes, sublayer stacks, parallel streams. |
| `synapse_solaris_component_builder` | Create a complete USD Component Builder for a production asset. |
| `synapse_solaris_create_variants` | Create material and/or geometry variants on a USD Component Builder asset. |
| `synapse_solaris_import_megascans` | Import a Megascans/Fab .usdc asset into a Component Builder with proper unit scaling, grounding, proxy generation, and material extraction. |
| `synapse_solaris_scene_template` | Create a full canonical Solaris scene skeleton with proper USD hierarchy. |
| `synapse_solaris_set_purpose` | Set the USD purpose on geometry within a Component Builder. |
| `synapse_solaris_shotsetup_karma_xpu` | Scaffold a render-ready Karma shot (camera, lights, render settings, .usd layer files). Undo does not remove files on disk. |
| `synapse_spatial_path` | Measure how a Solaris camera moves across the shot and how close it comes to the scene: travel, height, yaw sweep, a fitted arc radius and… |
| `synapse_spatial_trail` | Draw a camera's measured path in the scene as one guide curve: SYNAPSE writes one Python Script LOP above the node (display flag untouched,… |
| `synapse_validate_frame` | Validate a rendered frame for quality issues: black frames, NaN, clipping, fireflies. |
| `synapse_validate_ordering` | Walk a LOP network backwards from the render node, detecting ambiguous merge points where input order affects USD opinion strength. |
| `synapse_write_report` | Write a UTF-8 report/file to the local reports directory ($SYNAPSE_REPORTS_DIR, else <repo>/docs). |

## Copernicus (COPs)

**21 tools.**

| Tool | Description |
|---|---|
| `cops_analyze_render` | Report a COP node's resolution, planes and cook errors. |
| `cops_bake_textures` | UV texture baking SCAFFOLD: creates placeholder map nodes; does NOT bake or write files. |
| `cops_batch_cook` | Batch-cook multiple COP nodes sequentially. |
| `cops_composite_aovs` | Build a COP network to composite Karma AOV layers from EXR renders. |
| `cops_connect` | Connect two COP nodes together. |
| `cops_create_copnet` | Create a modern Copernicus 'copnet' network (H21 Copernicus, distinct from legacy cop2net). |
| `cops_create_network` | Create a legacy COP2 network ('cop2net', the old compositing context). |
| `cops_create_node` | Create a COP node inside a COP network. |
| `cops_create_solver` | Create Block Begin/End solver pair for iterative COP processing. |
| `cops_growth_propagation` | DLA-style growth solver: iterative dilate/blur/threshold from seed mask. |
| `cops_pixel_sort` | Pixel-sort scaffold by luminance/hue (placeholder kernel; node not cooked). |
| `cops_procedural_texture` | Configure a modern Houdini 22 Copernicus mono texture: private resolution Layer -> Fractal Noise. Use CopNet (new), not COP2. |
| `cops_reaction_diffusion` | Gray-Scott reaction-diffusion solver SCAFFOLD (placeholder #define-only kernel; node not cooked). |
| `cops_read_layer_info` | Read layer info from a COP node: resolution, data type, channels, cook status. |
| `cops_set_opencl` | Set OpenCL kernel code on a COP node for GPU-accelerated processing. |
| `cops_slap_comp` | Configure live viewport compositing overlay using COP output. |
| `cops_stamp_scatter` | Stamp image scattering with randomized transform per instance. |
| `cops_stylize` | NPR stylization: toon, risograph, posterize, edge detect. |
| `cops_temporal_analysis` | Cook a COP node across a frame range and report cook errors. |
| `cops_to_materialx` | Connect COP output to MaterialX shader via op: path for live procedural textures. |
| `cops_wetmap` | Wetmap effect: temporal decay from SOP velocity/collision in UV space. |

## TOPs / PDG

**19 tools.**

| Tool | Description |
|---|---|
| `tops_batch_cook` | Cook multiple TOP nodes in sequence, collecting per-node results and aggregate stats. |
| `tops_cancel_cook` | Cancel an active cook on a TOP node or network. |
| `tops_configure_scheduler` | Configure the local scheduler for a TOP network: max concurrent, working directory. |
| `tops_cook_and_validate` | Cook a TOP node with automatic retry on failure. Self-healing: cook -> validate -> dirty -> retry. |
| `tops_cook_node` | Cook a TOP node. Non-blocking by default: returns a task_id immediately while the cook runs in PDG, so Houdini stays responsive. |
| `tops_diagnose` | Diagnose failures on a TOP node: inspect failed items, scheduler config, upstream deps, and suggestions. |
| `tops_dirty_node` | Dirty a TOP node to clear cached results. Optionally dirty upstream nodes too. |
| `tops_generate_items` | Generate work items for a TOP node without cooking. Preview what a node will produce. |
| `tops_get_cook_stats` | Get cook statistics for a TOP node or network: work item counts by state and cook times. |
| `tops_get_dependency_graph` | Get the dependency graph for a TOP network: nodes, types, work item counts, and edges. |
| `tops_get_work_items` | Get work items from a TOP node with optional state filtering. |
| `tops_monitor_stream` | Start, stop, or check status of event-driven TOPS cook monitoring. |
| `tops_multi_shot` | Create a TOPS network for multi-shot rendering. |
| `tops_pause_cook` | Pause an active cook on a TOP network (in-flight items finish; no new items start). Use tops_resume_cook to continue. |
| `tops_pipeline_status` | Full health check for a TOP network: per-node status, aggregate stats, issues, and suggestions. |
| `tops_query_items` | Query work items by attribute value with filter operators (eq, gt, lt, gte, lte, contains, regex). |
| `tops_render_sequence` | Render a frame sequence via TOPS/PDG. Single-call interface for 'render frames 1-48'. |
| `tops_resume_cook` | Resume a paused cook on a TOP network. |
| `tops_setup_wedge` | Set up a Wedge TOP node for parameter variation exploration. |

## Scaffolds are labelled

A tool whose description says **SCAFFOLD** or *placeholder* creates nodes but does not do
the whole job. Read the description before you depend on one.
