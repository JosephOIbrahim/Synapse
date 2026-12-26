# What nobody has measured in Houdini 22.0.508 yet

One line each: `- [id] what | where it is used | how the PC measures it`. Add a line when your code
leans on something that isn't in the measured list. `scripts/dive_probe.py` measures them.

## The stand-in's switches (tests/dive/stand_in/world.py)
- [A01-ids-pass] a node that passes an attribute through keeps its data id (switch data_ids: shared / fresh / stale) | trace PASSED; stand-in | compare dataId() across null, color, wrangle, merge, switch, object_merge, subnet, output, compile
- [A02-ids-change] an attribute whose values changed gets a new data id (data_ids=stale is the other setting) | trace CHANGED/PASSED; stand-in | wrangle that edits Cd: compare dataId() before and after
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
