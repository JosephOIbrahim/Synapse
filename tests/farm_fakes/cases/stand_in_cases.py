"""Small USD scenes for the stand-in check. The Houdini probe builds the same ones."""

HEAD = '#usda 1.0\n(\n    defaultPrim = "set"\n)\ndef Xform "set" (kind = "group") {\n'
FULL = 'def Sphere "full" { token purpose = "render" }\n'
PROXY = 'def Cube "light" { token purpose = "proxy" }\n'


def tree(body='def Sphere "leaves" {}\n', kind="component", api="", loose="", name="tree"):
    schemas = '; prepend apiSchemas = ["GeomModelAPI"]' if api else ""
    return 'def Xform "{}" (kind = "{}"{}{}) {{\n{}\n{}}}\n'.format(name, kind, schemas, loose, api, body)


PAYLOAD = '; prepend payload = @./part.usda@'
PLANTED = {
    "a box": (tree(api='uniform token model:drawMode = "bounds"'), {}),
    "cards": (tree(api='uniform token model:drawMode = "cards"'), {}),
    "a group told to draw as a box": (
        tree(tree(), kind="group", api='uniform token model:drawMode = "bounds"\nuniform bool model:applyDrawMode = 1'), {}),
    "a proxy with no render version": (tree(PROXY), {}),
    "a part masked out by Configure Stage": (tree() + tree(name="rock"), {"mask": ["/set/tree"]}),
    "a payload left unloaded by Configure Stage": (tree(body="", loose=PAYLOAD), {"load": False}),
}
CLEAN = {
    "plain geometry": (tree(), {}),
    "a proxy beside its render version": (tree(PROXY + FULL), {}),
    "a proxy linked to a render version elsewhere": (
        tree('def Sphere "full" { token purpose = "render"\n rel proxyPrim = </set/spare/light> }\n') + tree(PROXY, name="spare"), {}),
    "a proxy beside geometry with no purpose": (tree(PROXY + 'def Sphere "leaves" {}\n'), {}),
    "a box draw mode that is switched off": (
        tree(api='uniform token model:drawMode = "bounds"\nuniform bool model:applyDrawMode = 0'), {}),
    "a box draw mode nothing applies": (tree(kind="assembly", api='uniform token model:drawMode = "bounds"'), {}),
    "a hidden object drawn as a box": (
        tree(api='uniform token model:drawMode = "bounds"\ntoken visibility = "invisible"'), {}),
    "a loaded payload": (tree(body="", loose=PAYLOAD), {}),
    "guides": (tree('def Cube "handle" { token purpose = "guide" }\ndef Sphere "leaves" {}\n'), {}),
    "an inactive unloaded part": (tree() + tree(body="", loose=PAYLOAD + "; active = false", name="old"), {"load": False}),
}


def write(folder, body):
    """The case as a USD file, with the part its payloads name beside it."""
    (folder / "part.usda").write_text('#usda 1.0\n(\n    defaultPrim = "part"\n)\ndef Xform "part" {\n def Sphere "s" {}\n}\n')
    path = folder / "scene.usda"
    # USD text wants each property and child on its own line.
    path.write_text((HEAD + body + "}\n").replace("{ ", "{\n").replace(" }", "\n}"))
    return path
