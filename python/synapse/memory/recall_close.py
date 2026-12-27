"""The saved decisions closest to a search that no decision answers in full.

``SynapseMemory.recall`` finds nothing when one word of the search is in no record, so that "the
turntable camera" isn't answered with the shot camera. But a model searches in its own words: "rim
light exposure" for "the rim stays at 4". Here a word that only names a kind of thing or setting
may be missing, and the thing itself has to be there. What comes back is offered as close, never as
a match, and says which words it doesn't have.

Words only: no store, no scene, no model.
"""
from __future__ import annotations

import re
from typing import Iterable, List, NamedTuple, Set

#: Words for one setting or quality, each row one idea. They say what about the thing is asked.
_SETTINGS = """
exposure brightness bright intensity level stop stops ev hot dim
lens focal focallength mm fov
aperture fstop dof bokeh
temperature kelvin warm warmth cool warmer cooler tint hue color palette
roughness rough gloss glossy glossiness shiny shininess coat reflection reflections reflectivity reflective matte sheen specular finish clearcoat
resolution res dimensions pixels size
sample samples sampling spp quality noise
denoise denoiser denoising
fps framerate
voxel voxels divsize density
substep substeps iterations
folder directory path location server disk drive storage
name naming names named prefix suffix convention
format extension filetype exr usd usdc usda abc alembic rat jpeg jpg png tif tiff vdb bgeo prores mov codec compression compressed
colorspace aces acescg srgb rec709 ocio
speed velocity pace
start begin first
end last length duration range
blur motionblur mblur shutter
visibility visible hide hidden invisible show
placement position distribution randomness random layout arrangement scatter scattering seed pattern spread
orientation direction rotation angle facing faces turn
ratio contrast balance
engine renderer xpu cpu gpu
height distance
strength toughness force
displacement bump amplitude
aov aovs pass passes
bounce bounces depth indirect
flicker flickering variation variations
timing cue
lifetime lifespan life age
subsurface sss
ior refraction refractive index
emission emissive glow glowing
units unit metres meters metre meter
mattes cryptomatte crypto
instance instances instancing instancers instancer
scale
number count amount quantity
softness soft hardness shadow shadows
opacity transparency transparent alpha
stability collision collisions accuracy
padding digits
versioning
bitdepth bit
overscan crop aspect framing composition
handles
mass weight
thickness
timing
"""
#: Words for one kind of thing.
_THINGS = """
camera cam shotcam
dome sky hdri hdr environment env ibl
texture textures map maps
material shader surface paint look lookdev shading
fog volumetric volumetrics haze mist atmosphere atmospherics
smoke pyro plume
fire flame flames
cloth vellum fabric garment
cape cloak
curtain curtains drapes drape
sparks spark embers ember
lava magma molten
explosion explosions blast detonation shockwave
terrain heightfield landscape
lamp lamps bulb bulbs practical practicals
moon moonlight
leaf leaves
metal chrome steel
road asphalt street tarmac
water ocean flip fluid sea liquid
rbd destruction fracture debris rubble pieces chunks shards
crate crates box boxes
robot bot droid mech android
car vehicle
drone quadcopter
floor ground
wire wires cable cables
rock rocks stone stones boulder boulders pebble pebbles
tree trees foliage vegetation
grass lawn
hair fur groom
crowd crowds agents extras population
background bg backdrop backplate
character hero lead
label sticker decal logo
sign signage neon
cache caches caching cached
render renders rendering karma final finals
deliver delivery deliverable deliverables output outputs handoff
simulation sim sims solver
closeup closeups cu
comp compositing nuke
proxy proxies
light lights lighting
key keylight
fill filllight
rim backlight kicker rimlight edgelight
sun sunlight
rain rainfall droplets
snow snowfall flakes powder
dust motes
particles particle
glass window windows
wall walls
frame frames
"""
#: Say what sort of record or use is meant. A decision has no need to repeat them.
_PLAIN = frozenset("""
value setting settings setup parameter parm attribute property option mode type kind style choice level target amount limit max maximum min minimum cap
range rule rules policy standard spec specs convention guideline guidelines requirement requirements approval approved signoff client director supervisor
shot shots scene scenes sequence sequences seq project show job episode whole entire every all production studio pipeline department
light lights lighting camera cam material shader geometry geo mesh model object objects asset assets element elements prop node nodes render renders rendering karma sim simulation solver
effect effects fx image map maps texture textures picture look lookdev design treatment version versions final finals preview previs test default standardized consistent
note notes record reason reasoning why explanation rationale history status preference strategy approach plan method process workflow management control configuration config
used using use set lock locked fixed keep kept change changed specific specified overall main primary current required preferred correct old new
file files data system exact artist team per each only always never lookup info information about details detail
volume surface body simulated scheme device separation isolation animation performance display interval restriction limitation requirement constraint instruction choice selection option feedback request budget behaviour behavior appearance type
""".split())

_UNITS = ((re.compile(r"^\d+(?:\.\d+)?mm$"), "lens"), (re.compile(r"^\d{4,5}k$"), "temperature"), (re.compile(r"^\d+fps$"), "fps"),
          (re.compile(r"^\d{3,5}x\d{3,5}$|^(?:2k|4k|6k|8k|uhd|hd|1080p?|720p)$"), "resolution"), (re.compile(r"^f\d+(?:\.\d+)?$"), "aperture"))
_WORD = re.compile(r"\d{3,5} ?x ?\d{3,5}|f/\d+(?:\.\d+)?|\d+(?:\.\d+)?[a-z]*|[^\W\d_]+")


class Close(NamedTuple):
    rows: list              # the records, best first
    missing: List[str]      # words of the search that the first one doesn't have


def _rows(text: str) -> dict:
    from .store import _fold_recall_word
    out: dict = {}
    for row in text.strip().splitlines():
        words = row.split()
        for word in words:
            for key in (word, _fold_recall_word(word)):
                out.setdefault(key, words[0])
    return out


class _Lists:
    settings: dict = {}
    things: dict = {}
    plain: Set[str] = set()

    @classmethod
    def ready(cls) -> None:
        if not cls.settings:
            from .store import _fold_recall_word
            cls.plain = _PLAIN | {_fold_recall_word(w) for w in _PLAIN}
            cls.things, cls.settings = _rows(_THINGS), _rows(_SETTINGS)


def _read(text: str) -> dict:
    """``{idea: the word as written}``: each word that says something, by its row's first word."""
    from .store import _RECALL_FILLER_KEYS, _fold_recall_word
    _Lists.ready()
    text = re.sub(r"(?<=[a-z])(?=[A-Z])|_", " ", text or "").casefold().replace("\u2019", "'")
    text = re.sub(r"\b(focal) (length)\b|\b(frame) (rate)\b|\b(motion) (blur)\b|\b(color) (space)\b|\b(colour) (space)\b|\b(close)[ -](ups?)\b|\b(key|fill|rim) (light)s?\b|\b(f)[ -](stop)s?\b",
                  lambda m: "".join(g for g in m.groups() if g), text)
    text = re.sub(r"\bdepth of field\b", "dof", re.sub(r"(?<=\d) (?=(?:mm|fps|k)\b)", "", text)).replace("colourspace", "colorspace")
    text = re.sub(r"n't\b|'\w+\b", "", text)
    out: dict = {}
    for word in _WORD.findall(text):
        word = word.replace(" ", "").replace("/", "")
        key = _fold_recall_word(word)
        if word in _RECALL_FILLER_KEYS or key in _RECALL_FILLER_KEYS:
            continue
        idea = next((name for shape, name in _UNITS if shape.match(word)), None)
        if idea:
            out.setdefault(idea, word)
        idea = idea if idea and not word[0].isdigit() else None
        idea = idea or _Lists.settings.get(word) or _Lists.things.get(word) or _Lists.settings.get(key) or _Lists.things.get(key) or key
        out.setdefault(idea, word)
    return out


def _is_setting(idea: str) -> bool:
    return idea in _Lists.plain or idea in _Lists.settings.values()


def find(query: str, records: Iterable, limit: int = 3) -> Close:
    """``records``: (text, record), newest first."""
    asked = _read(query)
    named = {i for i in asked if not _is_setting(i)}          # the thing itself
    about = set(asked) - named
    scored = []
    for age, (text, record) in enumerate(records):
        has = set(_read(text))
        things, settings = named & has, about & has
        lost = named - has
        real = settings - _Lists.plain
        if named and (len(lost) >= len(things) + len(real) or not (things or len(real) > 1)):
            continue
        if not named and not real:
            continue
        scored.append((-(2 * len(things) + 1.5 * len(real) + 0.5 * len(settings - real) - len(lost)), age, record, set(asked) - has))
    scored.sort(key=lambda row: row[:2])
    if not scored:
        return Close([], [])
    best = scored[0][0]
    rows = [row for row in scored if row[0] <= best / 2][:limit]
    return Close([row[2] for row in rows], [asked[i] for i in asked if i in rows[0][3]])
