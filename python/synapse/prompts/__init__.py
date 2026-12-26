"""What an artist typed, turned into something the panel can do. No hou, no Qt, no model.

``world``         what the scene and the panel hold right now, as plain values
``actions``       every action a prompt can start, with its values and its risk
``words``         numbers, colors, sizes and names out of a sentence
``shot``          the typed lines that check a shot, mark its look and ask what changed
``reader``        a sentence -> do it, ask one question, or leave it to the model
``reply``         an answer to the waiting question -> yes, no, a change, or something else
``conversation``  the one question that may wait, and what each new line does to it
"""
