"""How much a request may do before the artist says yes.

``look``     reads or opens something: runs at once
``tighten``  makes SYNAPSE do or send less: runs at once
``change``   edits the scene in one undo step: runs at once when nothing is left unclear
``consent``  writes files, loosens privacy, or deletes: always asks, and needs a typed yes
"""
LOOK, TIGHTEN, CHANGE, CONSENT = "look", "tighten", "change", "consent"
