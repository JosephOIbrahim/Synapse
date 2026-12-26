"""Going down into a scene and coming back with proof.

Three questions, answered by reading and measuring, with no model:

* ``trace``  -- which node made this attribute or value, and which ones changed it?
* ``why``    -- I changed this and nothing happened. What stops it?
* ``learn``  -- what does each slider move on this branch, and can a small trained model stand in for it?

``facts`` holds what an answer is made of. Every answer says how each part of it is known, and
names what it did not read. Reading never edits the scene and never cooks without asking.
"""
