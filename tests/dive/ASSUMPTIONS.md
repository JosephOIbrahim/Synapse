# What nobody has measured in Houdini 22.0.508 yet

One line each: `- [id] what | where it is used | how the PC measures it`. Add a line when your code
leans on something that isn't in the measured list. `scripts/dive_probe.py` measures them.

## The stand-in's switches (tests/dive/stand_in/world.py)
- [A01-ids-pass] a node that passes an attribute through keeps its data id (switch data_ids: shared / fresh / stale) | trace PASSED; stand-in | compare dataId() across null, color, wrangle, merge, switch, object_merge, subnet, output, compile
- [A02-ids-change] an attribute whose values changed gets a new data id (data_ids=stale is the other setting) | trace_values.Reader._sample: a large attribute with an equal id is compared on 2,000 elements and the answer says so, so a wrong guess can miss a change to a few elements but never passes on an id alone; stand-in | a wrangle, a Python SOP and an OpenCL SOP that edit Cd: compare dataId() before and after
- [A03-stage-rewinds] asking an upstream LOP for stage() moves the downstream stage already in hand (switch stage_rewinds) | trace_lop, reach; stand-in | hold A.stage(), call B.stage() upstream, read the held one (measured once; confirm)
- [A04-upstream-recook] geometry() on a clean, not displayed upstream SOP does not cook it again (switch upstream_recooks: both) | budgets, "nothing cooks"; stand-in | cookCount() before and after geometry()
- [A05-needs-cook-time] needsToCook() is False on a clean time-dependent node (switch time_dependent_needs_cook) | NEEDS_COOK; stand-in | cook a $F node, ask needsToCook()
- [A06-merge-order] in a Merge LOP the first input is strongest on a clash (switch merge_first_strongest) | trace_lop; stand-in | two edits of one attribute into merge, read the composed value
- [A07-active-layer] LopNode.activeLayer() holds only this node's edits (switch active_layer_accumulates) | trace_lop; stand-in | chain two edit nodes, list the specs in the lower node's activeLayer()
- [A08-indirect-input] on a wire from a subnet input, NodeConnection.inputNode() is the node outside (switch indirect_input_node: outer / none) | walk; stand-in | wire a subnet inner node to input 1 and print inputNode(), inputs(), subnetIndirectInput()
- [A09-dependents-wires] dependents() lists referencing nodes only, not wired outputs (switch dependents_include_wires) | reach, why; stand-in | null wired after a box with no reference: box.dependents()
- [A10-error-geometry] geometry() of a node that failed to cook returns None (switch error_geometry: none / raise) | walk; stand-in | object_merge with a bad path, call geometry()

## Fixed in the stand-in (one setting only)
- [A11-vector-names] vector parameter components are x y z, colors r g b a, attribcreate values 1..4 | stand-in parm names | list parm names on box, color, light, attribcreate
- [A12-newest-version] createNode of an unversioned name makes the newest version (scatter -> scatter::2.0) | stand-in | createNode("scatter").type().name()
- [A13-conn-index] NodeConnection.inputIndex() is the receiving input's number, outputIndex() the source's output | walk; stand-in | wire into input 2 of a merge and print both
- [A14-attrib-bytes] pointFloatAttribValuesAsString() returns the float32 values as bytes | trace value compare; stand-in | len and type of the result on a box
- [A15-menu-int] eval() of a menu parameter gives its index and evalAsString() its token, also where the catalog types it Int (color class) | stand-in, trace | read color class both ways
- [A16-referenced-parm] getReferencedParm() on a parameter that is not a channel reference returns itself | walk, why; stand-in | call it on a plain parameter
- [A17-subnet-output] a SOP subnet gives its output node's geometry, else its display node's | stand-in | subnet with both, compare
- [A18-errors-raise] cook() of a node whose input failed raises hou.OperationFailed and errors() is not empty | why; stand-in | cook() below a bad object_merge

## Learning from a branch (dive/learn). All off unless SYNAPSE_LEARN=1.
- [L01-vex] the two wrangles in learn/vex.py compile and give the Python model's numbers (checked here only as C++) | vex.py, network.prove | build on a box with two sliders; prove() compares and refuses on a mismatch
- [L02-hython-run] `hython run.py` with sys.path set imports synapse.dive.learn and takes a licence; a missing licence ends the process before started.json | job.start, Job.poll | start one job, and one with every licence in use
- [L03-backup-copy] hipFile.saveAsBackup() returns or writes one file, keeps the scene's name, and the copy moved beside the scene opens with the same $HIP results | job._scene_copy | compare the artist's cooked points with the worker's baseline (refused if they differ)
- [L04-hip-load] hipFile.load(path, suppress_save_prompt=True, ignore_load_warnings=True) opens in hython | worker.main | run one job
- [L05-same-bytes] the same node cooks to the same float32 bytes in the artist's session and in hython | job.plan sha, worker.baseline | run a job on a wrangle+mountain branch; a refusal here means the check needs a tolerance
- [L06-time-flag] SopNode.isTimeDependent() is True for a $F branch without cooking first | job.plan | ask before and after a cook (the worker also steps the frame)
- [L07-spare-sliders] subnet.setParmTemplateGroup with hou.FloatParmTemplate(name, label, 1, default_value=, min=, max=) adds sliders, and ch("../s0") reads them | network._fill, vex | build and move a slider
- [L08-range-warning] the Error SOP's errormsg1/severity1/enable1 exist with numerror left at 1, and detail("../solve", "synapse_outside", 0) drives enable1 | network._fill | set a slider past its range
- [L09-output-sop] an output SOP inside the subnet gives the subnet's geometry | network._fill | cook the subnet
- [L10-file-read] File SOPs in read mode load the .bgeo.sc written by hou.Geometry.saveToFile, detail float arrays included | network.write_model_geometry | build and inspect the model node's detail attributes
- [L11-array-detail] addArrayAttrib(Global, name, attribData.Float) then setGlobalAttribValue(name, tuple) stores the array, also for 100k values | network.write_model_geometry | round trip
- [L12-onnx-sop] nothing uses the ONNX SOP yet; model.onnx is written only on "save as ONNX" (matches in onnxruntime here) | onnx_out | load it in an ONNX SOP and compare with OUT_PREVIEW
- [L13-template-range] FloatParmTemplate.minValue()/maxValue() give the slider's shown range | job._slider | only when no range is given
- [L14-speed] the preview is faster on a branch worth learning (under 2x is refused) | network.prove | learn a slow smooth branch and read the speedup
- [L15-file-auto] a File SOP writes on cook when its mode is write, or auto with an input | worker.writes_files (refuses to measure) | cook one in each mode and look at the file time
- [L16-backup-unsaved] saveAsBackup() leaves the scene still marked as unsaved | job._scene_copy | change something, call it, ask hou.hipFile.hasUnsavedChanges()
- [L17-locked-asset] isInsideLockedHDA and isEditableInsideLockedHDA say which sliders can be set | job.plan | ask them on a node inside a shipped asset
- [L18-cache-writers] nothing but a File SOP upstream writes a file just by being cooked (a Python SOP or other writer would) | worker.writes_files | cook a branch with a File Cache in each mode
- [L19-switch-expression] the Python expression on the preview switch's input is read again when its "Show preview" box changes, and a Switch SOP cooks only the chosen input | network._switch | tick the box and watch which input cooks
- [L20-no-window] hou.isUIAvailable() is False in hython, hbatch and on a farm, so those renders take the original; a render started in the artist's window takes what the switch shows (no sound way to tell it apart was found) | network.CHOOSE | render the switch from hython and from the window with the box on
- [L21-flags-stay] creating the preview subnet and switch leaves the network's display and render flags where they were (they are put back if not) | network.build_network | build and look at the flags
- [L22-check-cooks] cook() on the original and on the preview's output in the artist's session gives current points after a slider moved | check.check_here | move a slider and run the check

## What a node or a setting reaches (dive/reach, dive/scene_code)
- [R01-code-followers] parmsReferencingThis() may or may not list a wrangle that reads the slider with chf() and a Python expression that reads it with hou.parm(); either way the answer lists the reader once | reach._followers | read a slider from a wrangle, a Python SOP and a Python expression in another object, print the list
- [R02-relative-ch] a relative path in chf() starts at the node that holds the wrangle's text, and in hou.pwd().parm() at the node itself | scene_code.absolute | a wrangle with chf("../../ctrl/tx") in another object, compare the values
- [R03-all-parms] reading every parameter of 5,000 real nodes fits in 6 seconds; if not, the answer is partly shown and names what was not read | scene_code.read_all | time reach on a big scene, with and without wrangles
- [R04-shipped-inside] a locked asset that came with Houdini reads nothing of the artist's by a fixed path inside, so its inside is read only when the question starts there or a link leads in | scene_code.read_all | list the code inside shipped assets that holds an absolute path
- [R05-off-entry] parmsReferencingThis() may or may not list an Object Merge entry that is off, and nothing of an entry that is off comes out; for other nodes with enable# it is only said that it may not be used | reach._entry_off, why_graph.setting_gate | two entries, the first off: ask who names each, count the points
- [R06-dependents-own] dependents(False) leaves out what depends on the nodes inside; if it doesn't, a node brought in from inside an object is said to depend on the object too | reach._next | an object with a null that another object merges in: ask the object

## Why a change doesn't show (dive/why)
- [W01-bypass-first] a bypassed SOP or LOP passes on input 1 only, unchanged | why bypass | merge of box and sphere, bypass it: point count; same with two lights on a stage
- [W02-hard-lock] isHardLocked() is True only when geometry() stays as it was after a change above | why frozen | lock a null, change the box above, compare points
- [W03-disabled-unused] a parameter with isDisabled() True is not used by its node, for the nodes in rag/catalog | why disabled | on 30 nodes: call updateParmStates(), change a greyed parameter, compare the result before and after
- [W04-conditionals] ParmTemplate.conditionals() has a DisableWhen key whose text names the parameters | why disabled (names the culprit; without it the answer stays general); walk.greyed asks nothing when a named setting could cook | print the rules of 30 nodes' settings after updateParmStates()
- [W05-control-tokens] the menu beside a Solaris value holds set, setexisting, block, none, and with none nothing is written | why disabled | light LOP, set xn__inputsexposure_control_wcb to each, read the stage
- [W06-object-displayed] ObjNode.isObjectDisplayed() is False when the flag is off here or on a parent | why object_off | subnet with its display flag off, ask the geo inside
- [W07-manual] in Manual update mode a changed node says needsToCook() True until Update is pressed | why updates | set Manual, change a box, read it, triggerUpdate, read again
- [W08-take-parms] Take.hasParmTuple() tells whether a take holds a setting; a ROP's take parm names the take it renders with | why take | include tx in a take, render with another, compare
- [W09-key-dropped] a value typed on an animated parameter between keys is dropped at the next frame change | why driven | keys at 1 and 10, type at 5, go to 6 and back
- [W10-empty-group] a SOP whose group pattern matches nothing works on nothing (not on everything) | why pattern | color with group=nothing_here: compare Cd
- [W11-color-replaces] a Color SOP with a constant color, on the same class and with no group, replaces every old Cd | why overwritten | two colors in a row, change the first, compare
- [W12-switch-clamps] the Switch SOP and LOP take the last input when the number is past it; walk.chosen_input decides | why switch | switch with 2 inputs, input=9
- [W13-last-modified] LopNode.lastModifiedPrims() lists the primitives of that node's last cook, without cooking | why opinion, pattern | light LOP and an edit with a pattern that matches nothing
- [W14-light-off] a light that is invisible, inactive or whose collection:lightLink holds nothing gives no light in Karma | why light | three small renders against one with the light on
- [W15-material-fallback] only bound materials, on what is visible for render, show in the picture | why material | unbound material on the stage, change it, compare two small renders
- [W16-poly-order] Geometry.countPrimType("Poly") gives the number of polygons, and answers without cooking; compare falls back to "can't tell" for other kinds | why no_effect | box, volume, packed
- [W17-definition] matchesCurrentDefinition() is False only for an unlocked asset that was changed | why notes | unlock an asset, ask, edit inside, ask again
- [W18-shipped-defaults] an expression that is a parameter's default in a shipped node reads only through that node's other settings (such as resolvercontext on USD Render) | why, upstream proof | list the catalog defaults with node() or op
- [W19-class-order] where several kinds of element have Cd, Alpha, N or uv, the viewport and the renderer take vertices, then points, then primitives, then the detail | why overwritten, a note in trace | a grid with red points and blue vertices: look and render
- [W20-shadow-default] inputs:shadow:enable counts as on when nobody sets it | why toggle | render a light with only shadow distance set
- [W21-named-only] the SOPs in why_data._READS_WHAT_IT_NAMES do nothing with an attribute that no setting of theirs names, but for the well known ones (P, N, pscale, uv and so on) | why overwritten says proven past them | run each on two inputs that differ in one odd attribute
- [W22-export-list] a wrangle writes what its Attributes to Create lists, and * is everything | why overwritten, by a wrangle | set it to one of two attributes
- [W23-assign-prims] lastModifiedPrims() of an Assign Material names the primitives it put a binding on; it is only asked when what comes in can't be read, and without it the answer says where it comes in could not be followed | why material | assign to two objects, print the list
- [W24-render-purpose] a render uses the "full" binding of an object, and the one without a purpose when there is no full one | why material | bind one material plain and one for full, render
- [W25-flag-moves] a null, a merge and an output hand a change on, so the end of such a branch shows it when the display flag is put there | why flag, "to see it" | put the flag there and look
- [W26-frame-only] reading a setting whose expression holds only numbers, the frame and simple functions cooks nothing | walk.works_alone, chosen_input, why_usd._typed | $F > 20 on a switch: cookCount() of its inputs before and after eval()
- [W27-null-control] a null object shows nothing itself: its transform goes only to its children and to what names it, its sliders to what reads them | why_readers | parent a box to a null, move the null, read both world transforms
- [W28-added-slider] a slider added to an object does nothing unless something reads it. A renderer's own settings are added sliders too, so the answer stays unproven | why._nobody_reads; isSpare() is P02 | list the spare parameters of a new geometry object
- [W29-states-asked] updateParmStates() marks nothing as changed, adds no undo step and cooks nothing by itself; where a rule names a setting whose expression could cook, it isn't called | walk.refresh: why disabled, reach, the slider list | save, count cooks and undo steps, call it on a Color SOP, look again
- [W30-asked-again] on a node that doesn't need to cook, working out a setting's expression cooks nothing, whatever nodes it asks | walk.readable: every setting that is read | npoints() of a box on a cooked sphere: cookCount() of both before and after eval()
- [W31-pending] Parm.isPending() is True for a value typed over keys without a key, until the frame changes; if it isn't, the answer says a typed value is gone when the frame changes, which holds either way (W09) | why driven | type between two keys, ask, leave the frame, ask again

## Tracing (dive/walk, trace*, reach). A wrong guess here gives "can't tell", unless the line says otherwise.
- [T01-later-output] geometry(output_index) and stage(output_index=) read a node's later outputs | trace_values, trace_lop | two-output subnet, read output 1
- [T02-indirect-order] subnet.indirectInputs() is in input order | walk._slot | wire inputs 1 and 3 of a subnet and print the list
- [T03-dots] a network dot answers inputConnections() or inputItem() | walk._source | box, dot, merge: inputs(merge)
- [T04-blockpath] both ends of a for-each name the other in blockpath; in a compiled block only the begin node has one (the catalog gives compile_end no blockpath) | walk.span | for-each from the shelf, compiled block
- [T05-outputidx] an Output SOP or LOP says its number in outputidx | walk.result | subnet with two Output nodes
- [T06-sop-switch-clamp] a SOP switch past its last input takes the last | walk.chosen_input; checked against the data | set 9 on a two-input switch
- [T07-layer-identity] a layer keeps its identifier() from one LOP to the next until a node adds a layer above it. If two different layers shared one, a weaker value with the same number could be named | trace_lop._silent | two light LOPs with the same exposure: print spec.layer.identifier after each
- [T08-active-layer-id] activeLayer().identifier is that of the layer the node edits, as listed in the property stack | trace_lop._elsewhere | print both on an edit node
- [T09-modified-prims] lastModifiedPrims() lists the prims a node edited, scripts included | trace_lop._targets; missing means a rewrite of the same value goes unmentioned | Python LOP that sets one light
- [T10-material-library-held] a Material Library always says needsToCook(), and stage() gives the held result when a node below it is cooked | trace_lop.current; if wrong, a trace cooks that one node | cookCount() before and after a trace
- [T11-usd-parm-names] hou.text.decodeParm() turns a LOP parameter name back into the USD property | trace_lop._setting; else no setting is named | trace exposure on a light and read setting
- [T12-hard-lock] isHardLocked() is there and True on a locked SOP | trace_sop._frozen; a trace always ends there | lock a color SOP, change its input, trace Cd
- [T13-packed] containsPrimType accepts the packed types by name | trace_values; else said as not read | pack a box, trace Cd
- [T14-object-merge-flag] an Object Merge pointed at an object brings its render node's geometry; checked against the data | trace_sop._object_merge | display and render flag on different nodes
- [T15-chop-override] parm.overrideTrack() is None unless a CHOP drives it | walk.holder | plain parameter and one with a motion effect
- [T16-same-elements] the SOPs in trace_sop._SAME_ELEMENTS give out every point and primitive as the one that came in, in the same order | trace says "changed" instead of "can't be compared" | run each on a grid with an id per point and compare the ids
- [T17-merge-fills] a Merge gives points from a branch without the attribute Houdini's default for it | a note in trace_sop._merge | merge a red box and a plain sphere, read Cd
- [T18-object-merge-turns] with Transform on, an Object Merge changes only P and attributes that turn (qualifier(), or the names N, v, up, orient, rest) | trace_sop._turned_along | move the object, compare Cd, N and a plain vector
- [T19-object-color] use_dcolor and dcolor on an object color its geometry in the viewport | a note in trace._object_look | turn it on for a plain box and look
- [T20-stash] a Stash SOP gives its stored copy whatever comes in, unless it holds nothing | trace_sop ends there, why says it stops there; with "Use Input When Stash Is Empty" both can't tell | stash a box, change the box, read the stash
- [T21-usd-same-layer] an opinion that a graft, duplicate or reference LOP brings from another place keeps its layer and spec path | trace_lop._from_another_place; else the answer is only partly shown | graft a light, print its property stack before and after
- [T22-lights-read-inputs] renderers read inputs:exposure on a light and leave a plain exposure alone | trace_lop._property | set both on one light and render
- [T23-caches] with Load from Disk on, a File Cache, DOP I/O, RBD I/O, Vellum I/O and Character I/O give the file and nothing of their input; a File SOP in auto or read gives the file | walk.disk, trace, why | save 9 points, load them over a box, change the box
- [T24-shader-places] a shader inside subnets of a Material Library is written below the subnet's prim, or with the subnet's name in front of its own | trace_shader finds the node by that and checks its value; else "can't tell" | a surface two levels down: list the prims
- [T25-connector-settings] a Subnet Connector holds its kind in connectorkind and its name in parmname; MtlX nodes hold other kinds of value in names such as value_color3 | trace_shader | make both and read them
- [P01-primpath] a light or edit LOP names the prim it writes in primpath or primpattern | server/dive_read._prim_of; else the trace starts at the node itself | read both on a light LOP and an edit properties LOP
- [P02-is-spare] a slider an artist added answers True to isSpare() | server/dive_read.sliders; else every number setting on the node is offered | add a float to a null and print isSpare()
- [P03-usd-setting-names] a USD light setting is spelled xn__inputs<name>_xxx and its menu has _control in the name | server/dive_read.settings; else the setting is not matched and the whole node is looked at | list the parm names on a light LOP

## Model files (dive/model.py). `hython scripts/dive_probe_model.py --out model_probe.json` measures these
- [M01-by-place] both ONNX nodes match tensors to the model by place and never by name (SideFX's page says so) | model._order: other names are not a fault | two inputs with the names swapped and the shapes right: it cooks
- [M02-shape-end] a shape setting ends at its first 0, and -1 is worked out from how much arrives | model._slots, filled | read Input Tensor Shape after Set Up Shapes from Model; cook with -1, 3
- [M03-refused] the node has an error when the shape set differs from the model's fixed sizes | model.compare_input FOUND | set -1, 4 on a model that wants -1, 3 and read errors()
- [M04-type] the node sends the type set in Input Tensor Element Data Type and has an error when the model wants another | model.compare_input FOUND | set Int32 on a float32 model and read errors()
- [M05-from-one] the settings of an entry count from 1: input_name1, input_shape1 | model._slots tries 1 and then 0 | read parm names on an ONNX SOP
- [M06-newest] Houdini 22's ONNX Runtime loads operator set 21 and refuses 22 | model.file_checks | cook the same model saved with 21 and with 22
- [M07-batch-limit] with Limit Batch Size on, only the first size is cut into batches | model.compare(batched): the first size is not compared | 8 points through a model fixed to 4, limit 4
- [M08-batch-mode] Batch Mode, Uniform or Dynamic, changes how it runs and not which shapes fit | not looked at; if it does, some findings would be wrong in one of the two | cook the good and the bad setup in both modes
- [M09-missing] an attribute named in Data that isn't there gives the node an error | model._Data.attributes FOUND | name one that isn't there and read errors()
- [M10-current] errors() of a node that is up to date is about its settings now, and a node that failed to cook answers False to needsToCook() | the note with Houdini's own message | fail a cook, read both
- [M11-regression-row] ML Regression Inference in Single mode sends all its inputs as one row, so the model's size without its first is the number of values | model._regression | a model of 1 x 24 with 8 points of P cooks, and with 9 points it has an error
- [M12-tile] ML Volume Tile Inference sends Input Fields x (Tile Size + 2 x Input Padding) cubed | model._tiles | a model fixed to 1 x 8 x 8 x 8, tile 4 and padding 2
- [M13-volume] a volume primitive answers resolution(), its type() ends in Volume, and its name is in the name attribute | model._Data.volumes | a volume SOP of 4 x 5 x 6
- [M14-layer] CopNode.layer(output).bufferResolution() is width, height and channelCount() the channels, without a cook on a clean node | model._Data.image; else "can't be compared" | a constant COP, cooked, then layer()
- [M15-own-operators] Houdini adds no operators of its own to ONNX Runtime | model.file_checks calls an unknown operator FOUND | the message on a model with an operator nobody defines names that operator
- [M16-epoch-off] ML Train Regression writes Models Folder/Base Name.onnx and reads Data Set Folder/Base Name.raw | model._writes; only file names and dates are compared | needs a real training run: read the folder after one
