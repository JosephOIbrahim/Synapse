"""SYNAPSE: open the Synapse panel once, on the first interactive launch.

Houdini runs every pythonX.Ylibs/uiready.py on the Houdini path once the UI is
ready (interactive sessions only). The logic lives in
scripts/python/synapse_first_run.py. This file never raises.
"""
try:
    try:
        import synapse_first_run
    except ImportError:
        import importlib.util
        import hou
        _path = hou.findFile("scripts/python/synapse_first_run.py")
        _spec = importlib.util.spec_from_file_location("synapse_first_run", _path)
        synapse_first_run = importlib.util.module_from_spec(_spec)
        _spec.loader.exec_module(synapse_first_run)
    synapse_first_run.schedule()
except Exception:
    pass
try:
    # From here on SYNAPSE sees scenes being opened and saved, also before its panel is open.
    import hou
    from synapse.touched import capture
    capture.watch(hou)
except Exception:
    pass
