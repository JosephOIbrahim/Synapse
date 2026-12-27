# Controls and fixes

[Back to the README](../README.md) · [Workflows](workflows.md) · [First session](getting-started/quickstart.md)

## Controls

| I want to… | Open or use… |
|---|---|
| Change the generation model | The model name at the top, or Connect models. |
| Be asked once, not before every task | Connect models, then Use this model. A cloud or remote model asks once: Allow for this session, or Ask each task. Revoke it in the lightning menu. |
| Keep every request on this computer | Local only, in the lightning menu. Only a model checked as running on this computer gets project content. It is a SYNAPSE request rule, not a firewall. |
| Add my JEV / TypeSafe key | Connect models, then JEV / TypeSafe key setup, then Save session key. [Setup guide](getting-started/jev-setup.md). |
| Make more room for my prompt | Drag the short bar on the top edge of the prompt box. |
| Find an action | Commands in the prompt box, `/` in an empty prompt, or Ctrl+K. It opens in the order of the work: Read, Check, Fix, Build, Render, Decisions, Setup. |
| Do it by typing instead | Type it in plain words, such as "scene report", "local only on" or "cache the sim". SYNAPSE reads the line before any model does. An unsure or risky one asks first. [What it understands](releases/v5.107.0.md#ask-for-it-on-by-default). |
| Put nodes in a subnet | Select them, then type "put these in a subnet called legs". One undo step, no model call. |
| See how the network is coming along | Type "how is the network coming along?". SYNAPSE reads the Solaris network, with no model: loose wires, the first error or warning, and what the shot holds. |
| Start over in the same scene | The lightning menu, then New conversation. "Restore last session" in Commands brings the one before back. |
| Check a simulation cache | Type "is the cache up to date?". It checks each File Cache node and says what changed since. [What it can tell](releases/v5.110.0.md#simulation-caches). |
| Compare the viewport before and after a change | Sight in the prompt box. It is off at first and needs a Python with OpenCV. |
| See what selected nodes do | Identify in the prompt box, or send `/identify`. |
| Lay out my nodes | Select them, then Flow in the prompt box. The arrow on the button sets top to bottom or left to right. It also draws every wire in the network smooth, unless you turn off Smooth wires in that menu. One undo step. |
| Tidy each build | On from the start. After a task makes nodes, SYNAPSE lines up those nodes only. It adds an undo step only when it draws or changes a box or a note. It adds notes to your scene, and the model can read them. Turn it off with Organise after each build, in the lightning menu. |
| Read what a button does | Press and hold it. Holding does not click, except on Stop. |
| Read how the shot's camera moves | Send `/spatial`. It draws the path in one undo step, with no model call. |
| Find where a value comes from | Ask "where does Cd come from on OUT", or send `/trace Cd on OUT`. "Why did nothing change on key" is `/why`, and "what does this slider affect" is `/reach`. SYNAPSE follows it into nested networks and shows each step. No model call; nothing in the scene changes, and it asks before anything cooks. |
| Check a shot before it goes on | Type "check this shot", or send `/check`. It reads what the render node gets and lists what will bite, what is unsure and what stands in for something. "Mark this look", then "what changed since the mark", lists what differs. No model call; nothing in the scene changes. |
| Take back the last request | Type "undo that". It takes back all SYNAPSE did for it, when nothing of yours came after. Files on disk stay. |
| See what we decided | Type "what have we decided so far?", or click the number of decisions in the header. "Forget the decision about the key" takes one back. |
| Find out whether SYNAPSE set something | Select the node and ask "who touched this", or send `/who`. It says what SYNAPSE set, when, and whether it changed since. "Not recorded" doesn't mean a person did it. After you open a scene again, it names SYNAPSE only if SYNAPSE was running when that file was saved; otherwise it can't tell, and says why. No model call; nothing in the scene changes. |
| Take back what SYNAPSE set | Send `/take-back` for the selected node, `/take-back today` or `/take-back all`. It lists each setting first, and leaves values you changed since. One undo step. |
| Clear SYNAPSE's records from a scene | Send `/strip-records` before a scene leaves the building. It also takes out the words of a request that older releases wrote in SYNAPSE's sticky notes and shot setups. It leaves the note with a node path that a saved decision puts on its nodes. It asks first, with a list. One undo step. |
| Switch SYNAPSE's new work off and on | Send `/own-layer`. From then on what SYNAPSE adds to the stage right after its switch sits on a USD layer of its own: lights, light links, materials, cameras and render settings. `/own-layer off` leaves all of it out, also in a render from that scene, and `/own-layer on` brings it back. A null or render node at the end stays after the switch and follows it. What SYNAPSE set on your own nodes isn't on that layer. |
| Keep the history in the USD | Send `/usd-history`. It is off until you do. One node then notes, on each USD setting that still holds what SYNAPSE set, the numbers before and after, the day, and "local model" or "cloud model". No request words, names or paths. Anybody can edit a USD file, so it is a note, not proof. `/usd-history off` takes the node out. |
| Get a written report on the scene | Send `/report`. It lists what is broken and where, and what was not read, and saves a page you can open or print. No model call; nothing in the scene changes. |
| Ask what SYNAPSE remembers about this scene | Ask in plain words. It reads this scene's saved notes first, and it says the answer is recalled, not measured again. |
| Import a World Labs Atlas splat scene, or a Gaussian `.spz` / `.ply` | World Labs import… in the lightning menu. [Import flow and limits](architecture/overview.md#world-labs-import). |
| Connect the SideFX help library | Follow [Build and connect](studio/SIDEFX_LIBRARY.md#build-and-connect); Scout searches the published local index. |
| Check a connection | Connect, then Doctor. |

Saving a JEV key keeps it in memory until Houdini closes.

**Saving the key does not enable JEV, verify it or grant data permission.** The setup guide walks through those separate controls.

## When a turn stops

To stop one yourself, see [Three ways to stop](../README.md#three-ways-to-stop).

**A turn also stops itself.** It ends after 25 tool rounds, 10 minutes or 3,000,000 input tokens, whichever comes first. The last line of the reply says which limit it reached, and no tool runs after that line.

The numbers are `_MAX_TOOL_ITERATIONS`, `SYNAPSE_TURN_BUDGET_S` and `SYNAPSE_TURN_BUDGET_TOKENS` in `python/synapse/panel/claude_worker.py`.

## When you get stuck

| What you see | Try this first |
|---|---|
| No Synapse pane | Open the Synapse shelf tab, or New Pane Tab, then Synapse. Still none: restart Houdini, then [verify installation](getting-started/installation.md#verify-the-installation). |
| "SynapseHandler could not be loaded (…)" | The message names the failing import and says it is a panel import/setup error, not a Houdini connection problem. Check the named module and the seat's Python environment. Producer: `python/synapse/panel/tool_executor.py`. |
| Missing Ollama models | Start Ollama, then reopen Connect models and Check connection. |
| Unsure where the TypeSafe key goes | [JEV key setup](getting-started/jev-setup.md#add-your-key). |
| No saved suggestion | Read its reason. A checked record, matching version and project memory owner are required. |
| Build running away | Use [Cancel cook or Emergency halt](../README.md#three-ways-to-stop), then inspect the scene. |
| Identify bubbles say "Not in the local SideFX library" | [Build and connect the SideFX library](studio/SIDEFX_LIBRARY.md#build-and-connect), then restart Houdini. |

---

[Back to the README](../README.md)
