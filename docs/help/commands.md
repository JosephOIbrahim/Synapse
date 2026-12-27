# Commands without breaking your flow

Choose **Commands** in the prompt box, press **Ctrl+K**, or type `/` into an
empty prompt. It opens on the main rows, in seven groups that follow the order
of the work:

- **Read** the scene: what is in it, and where a value comes from
- **Check** the shot: what will go wrong, and what changed
- **Fix** and direct: undo, lights, camera, materials
- **Build** a setup, from the tested ones first
- **Render** and cache
- **Decisions** and history: what was agreed, and earlier conversations
- **Setup**: models, the installation and this help

Choose a group to see all its tools. Typing searches everything, or the group you
chose. Old names still work: `identify` finds **What do the selected nodes do?**
With a light, camera, material, cache, render node, TOP node or groom selected, the
rows for it also stand at the top. Nothing else changes its place.

Use the arrow keys and Enter to choose, or click a result. **Escape** closes
the menu and returns to your draft. When nothing matches, **Clear the search**
brings back all choices. Each fresh opening starts with all choices.

**/events** opens local work updates. **/saved-recipes** opens the local network
library. **/report** writes a scene report. **/build** opens the Solaris setups. These choices do not send a prompt and remain available while a model
task runs. Other tool and recipe choices follow SYNAPSE's existing model and
sharing rules. Selecting a choice keeps the draft you were writing.

**/check** says what will bite in the shot and **/changes** what differs from the
marked look. They send no prompt either, but wait until a running model task is done.

You can also type a request in plain words, such as `scene report` or `open
updates`. SYNAPSE reads it before any model does. The help page lists more, under
**Type it**.

The prompt box holds every control. Attach, Commands, the six for work on the
scene (Build, Networks, Flow, Identify, Sight and Render) and Send stand on its
bottom edge. In a narrow panel the six take rows of their own. The lightning menu
holds Updates and Connect models, and the model's name and where it runs are at the
top right.

Use the SYNAPSE shelf button to open the panel. It brings back an existing
SYNAPSE tab, or opens a new docked tab when a pane is available. New panels open
SYNAPSE directly, avoiding the width inherited from Houdini's start page. Houdini
hides its Python Panel toolbar for this direct opening. Existing tabs keep their
current layout; the shelf button does not resize them.
