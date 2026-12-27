"""Which node and setting answers a request about light, camera, material or render.

Asked in plain words ("the shadows look too hard"), the lookup used to hand the local model a page's opening, which
names no setting, and the model then made one up. Each row here says what an artist may ask, the settings that do it
and one line on how. Names are the catalogue's own; tests/test_look_settings.py holds them to the shipped parameter
list, and a setting the running build doesn't have is left out.

A row is asked for by phrases. In a phrase every word must be in the request, in any order; "/" means either word.
Words are compared by their stems, and a word in SAME stands for everything listed there.
"""
from __future__ import annotations

import re
from typing import Dict, FrozenSet, List, NamedTuple, Tuple

from .knowledge import _stems, is_a_sentence


class Row(NamedTuple):
    asked: str
    settings: str
    how: str


SAME: Dict[str, str] = {
    "light": "light lights lamp lantern bulb candle torch headlight fixture sconce",
    "sun": "sun sunlight sunshine daylight",
    "key": "key rim fill bounce kicker backlight",
    "surround": "dome hdri hdr skydome environment envmap panorama",
    "dark": "dark darker dim dimmer gloomy murky underexposed black",
    "bright": "bright brighter brighten overexposed blown hot strong stronger weak weaker intensity brightness",
    "hard": "hard harder harsh harsher crisp crisper sharp sharper razor",
    "soft": "soft softer soften softness gentle gentler feather feathered blurry penumbra",
    "warm": "warm warmer cool cooler cold colder temperature kelvin tungsten orange blue tint",
    "noise": "noise noisy grain grainy speckle speckled speckly speckles sizzle sizzling dots",
    "slow": "slow slower slowly forever faster quicker quick speed",
    "picture": "picture pictures image images frame frames exr exrs render renders rendered rendering karma",
    "pass": "pass passes aov aovs layer layers channel channels",
    "comp": "comp compositing compositor compositors nuke post",
    "folder": "folder folders directory path filename location",
    "texture": "texture textures map maps photo jpg png tex",
    "rough": "rough rougher roughness glossy glossier gloss polished matte satin dull wet",
    "blur": "blur blurs blurry blurred bokeh defocus defocused",
    "see": "see seen show shows showing visible appear appears appearing reflection reflections",
    "hide": "hide hidden invisible disappear vanish",
    "big": "big bigger large larger size scale small smaller",
    "bumpy": "bump bumps bumpy dents pores ridges grooves relief",
    "metal": "metal metallic metalness steel chrome copper brass gold iron aluminium aluminum",
    "glass": "glass crystal window windows bottle transparent transparency",
    "camera": "camera cam",
}

_LIGHT_EXPOSURE = "lop/light xn__inputsexposure_vya, lop/distantlight xn__inputsexposure_vya, lop/domelight xn__inputsexposure_vya"
_RENDER = "lop/karmarendersettings"

ROWS: Tuple[Row, ...] = (
    # -- light -------------------------------------------------------------------------------------------------------
    Row("light bright; light dark; shot dark; scene dark; key bright; key dark; light exposure; light stop; surround bright; surround dark; interior dark; picture dark",
        _LIGHT_EXPOSURE, "Up 1 is twice as bright, down 1 is half. Leave Intensity at 1."),
    Row("sun bright; sun dark; sun exposure", "lop/distantlight xn__inputsexposure_vya, lop/karmaphysicalsky sun_exposure",
        "Up 1 is twice as bright, down 1 is half. Use the node the scene already has."),
    Row("sun low; sun high; sun position; sun angle; sun direction; time day; golden hour; sunset; sunrise; dusk; dawn; noon; sun move",
        "lop/karmaphysicalsky solar_altitude, lop/karmaphysicalsky solar_azimuth, lop/distantlight r",
        "Altitude is the height above the horizon in degrees, azimuth the direction."),
    Row("shadow soft; shadow hard; shadow edge; light soft; light hard; shadow blur; light big",
        "lop/light xn__inputsradius_mva, lop/light xn__inputswidth_zta, lop/light xn__inputsheight_mva, lop/distantlight xn__inputsangle_zta",
        "A bigger light gives softer shadows: radius for sphere and disk, width and height for a rectangle, angle for a distant light or the sun."),
    Row("shadow sun soft; shadow sun hard; sun soft; sun hard", "lop/distantlight xn__inputsangle_zta, lop/karmaphysicalsky angle",
        "Bigger is softer. The real sun is about 0.53 degrees."),
    Row("light warm; key warm; surround warm; light color; light colour; key color; key colour; color temperature; colour temperature",
        "lop/light xn__inputscolorTemperature_wcb, lop/light xn__inputsenableColorTemperature_omb, lop/light xn__inputscolor_zta",
        "Switch on Enable Color Temperature first. 3200 is warm lamp light, 6500 neutral, 9000 cool."),
    Row("spot/spotlight cone; spot/spotlight narrow/tight/tighter/wide/wider; light cone; light narrow/tight/tighter/spill; beam narrow/tight/tighter/wide/wider; spotlight edge; spotlight soft; spotlight hard",
        "lop/light xn__inputsshapingconeangle_wcbhe, lop/light xn__inputsshapingconesoftness_shbhe",
        "The angle narrows the beam, the softness feathers its edge."),
    Row("ies", "lop/light xn__inputsshapingiesfile_n8ahd", "The path of the .ies file."),
    Row("surround texture; surround picture; surround load/use/swap/add/file; sky image/photo; light environment",
        "lop/domelight xn__inputstexturefile_r3ah", "The path of the .hdr or .exr."),
    Row("surround rotate/spin/turn/turned/orient; sky rotate/spin/turn", "lop/domelight r", "Turn it around Y, the middle value."),
    Row("physical sky; sky sun; clear sky; sky hazy/haze/turbidity", "lop/karmaphysicalsky turbidity, lop/karmaphysicalsky sky_exposure, lop/karmaphysicalsky solar_altitude",
        "Karma Physical Sky makes the sun and sky together. Higher turbidity is hazier."),
    Row("shadow kill/just/only/remove one/object/chair; light only/just/exclude/ignore/affect/affecting/link/linking; key only/just/exclude/ignore/affect; light linking; light not hit",
        "lop/lightlinker link_prim_#, lop/lightlinker link_includes_#, lop/lightlinker link_excludes_#", "One rule for each light: the light, then what it does or doesn't reach."),
    Row("shadow off; shadow disable; light no shadow; stop casting shadow; light cast shadow", "lop/light xn__inputsshadowenable_e5ag",
        "Set its control to \"set\", then switch it off."),
    Row("shadow color; shadow colour; shadow tint/black/blue; shadow lighter; lift shadow", "lop/light xn__inputsshadowcolor_r3ag, lop/domelight xn__inputsexposure_vya",
        "A little more dome or fill light looks more natural than a coloured shadow."),
    Row("light highlight/highlights/specular; key specular", "lop/light xn__inputsspecular_vya, lop/light xn__inputsdiffuse_8wa",
        "Multiplies this light's highlights, or its diffuse part."),
    Row("light normalize; light resize bright; light big bright", "lop/light xn__inputsnormalize_i0a", "On: the brightness stays the same when the light changes size."),
    Row("gobo; light pattern; cucoloris", "lop/lightfilterlibrary filternet", "Build a Karma gobo filter in it, then name it in the light's Light Filters."),
    Row("flag light/set/beam; beam clip/clipped/cut; beam spill clip/clipped/cut/flag; light blocker; block light window/key/wall", "lop/karmablockerlightfilter primpath", "The box or sphere it draws cuts the light it is given to."),
    Row("light rays/shaft/shafts/beams; dusty air; god rays; volumetric; fog; atmosphere; mist light; haze light", "lop/karmafogbox density", "Start low, about 0.05, and place the box over the set."),
    Row("window noise light; window noise sun; window noise surround; window interior noise; window light interior; portal", "lop/portallight primpath, lop/domelight portals", "Put a portal in the window and name it in the dome light's Portals."),
    Row("light balance; light mix; light all together; compare light; solo light", "lop/lightmixer primpattern", "Lists the scene's lights, to solo, mute and balance them."),
    Row("three point/pointlight; light rig; light setup; light set up; add light; new light; another light; need light; rectangle light; extra light; create light; put light; place light; key light add",
        "lop/light lighttype, lop/light xn__inputsexposure_vya, lop/light t", "One Light node for each lamp. Type picks sphere, disk, rectangle and so on."),
    # -- camera ------------------------------------------------------------------------------------------------------
    Row("turn off dof; dof preview; depth field; blur background; blur foreground; background soft; dof; bokeh; shallow focus; aperture; everything focus; background focus; fstop; f-stop; blur behind; background melt/soft/separate; soft focus",
        "lop/camera fStop, lop/camera focusDistance, " + _RENDER + " enabledof", "A lower F-Stop blurs more, and 0 switches it off. Focus Distance is what stays sharp."),
    Row("focus; focus distance; focus pull; rack focus; out focus; camera soft; sharp face", "lop/camera focusDistance, lop/camera fStop",
        "The distance from the camera, in scene units. Key it to pull focus."),
    Row("camera wide; camera wider; focal; camera zoom; lens wide/wider/long/longer/swap/change; view wide/wider/tight/tighter; camera longer/long/telephoto; 35mm; 50mm; 85mm; 24mm; 18mm; 100mm; 135mm; mm; flatten perspective; distorted close; wide distortion; millimeter; millimetre; field view; closer without moving; camera tighter",
        "lop/camera focalLength", "In millimetres. Longer is tighter, 24 is wide, 85 is a portrait lens."),
    Row("sensor; film back; filmback; camera match; camera body; plate match; match photo view/framing/lens/camera; anamorphic; aperture horizontal",
        "lop/camera horizontalAperture, lop/camera verticalAperture, lop/camera focalLength", "The real sensor's size in millimetres, 36 by 24 for full frame."),
    Row("camera cut/cutting/clip/clipped/clipping/slice/sliced; near plane; far plane", "lop/camera clippingRange", "Near and far distance. Lower the first when close objects are cut."),
    Row("camera look/looks/aim/point/follow/following/track/facing; keep center; keep centre; stay pointed; point keep; aim at", "lop/camera lookatprim, lop/camera lookatenable, lop/lookatconstraint target",
        "Switch on Enable Look At and name the object."),
    Row("turntable; spin around; orbit; camera around; slow spin; rotate presentation", "lop/xform r, lop/camera r",
        "Key the middle value from 0 to 360 over the frame range, on the object or on a transform above the camera."),
    Row("camera move/dolly/push/pull/raise/lower/higher; push in; pull back; dolly; camera height; camera position", "lop/camera t, lop/camera r", "Translate moves it, rotate turns it."),
    Row("camera tilt/roll/dutch/pan; horizon; dutch", "lop/camera r", "In degrees: X tilts, Y pans, Z rolls."),
    Row("shift lens; lens shift; perspective straight; vertical straight; nudge frame up/down/left/right not tilt; nudge frame; without tilt/tilting; recenter; reframe",
        "lop/camera horizontalApertureOffset, lop/camera verticalApertureOffset", "Slides the picture without turning the camera."),
    Row("camera exposure; open camera; stop camera; picture overexposed; without light bright; not touch light; exposure whole/overall", "lop/camera exposure", "In stops, for the whole picture, without touching a light."),
    Row("background plate; plate behind; backplate; camera background image", "lop/backgroundplate plate, lop/camera xn__houdinibackgroundimage_xcb",
        "Background Plate renders behind the scene. The camera's Background Image is for the viewport only."),
    Row("motion blur; shutter; blur moving; motion streaks; streaky; blur fast; no blur moving", _RENDER + " enablemblur, lop/camera xn__shutteropen_0ta, lop/camera xn__shutterclose_nva, lop/motionblur sample_count",
        "A longer shutter blurs more: open -0.25 and close 0.25 is a 180 degree shutter. Geometry without time samples needs a Motion Blur node."),
    Row("motion blur steps/stepped/segments/curved/spinning/rotating; blur steps/straight; motion samples", _RENDER + " xformsamples, " + _RENDER + " geosamples",
        "More time samples make a curved blur, transform for moving objects and geometry for deforming ones."),
    Row("no blur sim; no blur mesh; no blur point; point count blur; velocity blur; blur simulation; particles blur", _RENDER + " vblur, lop/motionblur computevelocity, " + _RENDER + " instance_vblur",
        "Geometry whose point count changes needs velocity blur and a v attribute on the points."),
    Row("orthographic; ortho; top down view; plan view; no perspective; isometric", "lop/camera projection, lop/camera horizontalAperture", "Orthographic, and the aperture then sets how much is in view."),
    Row("camera curve/path/ride; camera follow path; fly along curve/path; travel along curve/path; path animation", "lop/followpathconstraint source, lop/followpathconstraint soppath, lop/followpathconstraint pos", "Key Position from 0 to 1 to travel along it."),
    Row("camera attached/bolted/parent/parented/mount/mounted/stuck; parent to; ride along; attach to", "lop/parentconstraint source, lop/parentconstraint target", "The object that moves, then the one it follows."),
    Row("overscan; extra pixels; extra border; padding edge; wider than frame", _RENDER + " dataWindowNDC", "-0.05, -0.05, 1.05, 1.05 adds 5 % on every side."),
    Row("aspect; aspect ratio; widescreen; letterbox; square format; vertical format; portrait format", _RENDER + " resolution, lop/camera aspectratio", "Set width and height to the wanted shape."),
    # -- material ----------------------------------------------------------------------------------------------------
    Row("shiny; dull; glossy; rough surface/material/wood/floor/table; surface rough; material rough; less shiny; more shiny; too shiny; reflective; reflection blurry; reflection sharp; rough look/looks",
        "vop/mtlxstandard_surface specular_roughness, vop/mtlxstandard_surface specular", "0 is a mirror, 0.3 satin, 0.6 and up dull."),
    Row("metal look/looks/surface/material/make/real/worn; metalness", "vop/mtlxstandard_surface metalness, vop/mtlxstandard_surface specular_roughness, vop/mtlxstandard_surface base_color",
        "Metalness 1 for bare metal, 0 for paint and rust. The base color is then the metal's color."),
    Row("glass material/look/looks/clear/through/refract/make/shader/black; refraction; see-through; index refraction; ior", "vop/mtlxstandard_surface transmission, vop/mtlxstandard_surface specular_IOR, " + _RENDER + " refractionlimit",
        "Transmission 1 and roughness 0 for clear glass, IOR 1.5. Black glass usually needs a higher Refraction Limit."),
    Row("glow; glowing; emissive; emission; neon; lit screen; screen light", "vop/mtlxstandard_surface emission, vop/mtlxstandard_surface emission_color", "Emission is how strong it glows."),
    Row("skin look/looks/shader/material/red; wax look/looks/material/shader; translucent; subsurface; sss; light through leaf/leaves/ear/ears", "vop/mtlxstandard_surface subsurface, vop/mtlxstandard_surface subsurface_radius, vop/mtlxstandard_surface subsurface_scale",
        "Subsurface is the mix, scale is how deep light travels in scene units."),
    Row("clear coat; clear lacquer; clearcoat; varnish; lacquer; car paint; coat", "vop/mtlxstandard_surface coat, vop/mtlxstandard_surface coat_roughness", "Coat 1 puts a clear shiny layer on top."),
    Row("velvet; fuzz; fuzzy fabric; fabric edge; peach; sheen", "vop/mtlxstandard_surface sheen, vop/mtlxstandard_surface sheen_roughness", "A soft edge glow, as on cloth."),
    Row("soap bubble; oil slick; iridescent; rainbow; thin film", "vop/mtlxstandard_surface thin_film_thickness, vop/mtlxstandard_surface thin_film_IOR", "In nanometres, about 300 to 600."),
    Row("brushed; anisotropic; anisotropy; stretched highlight", "vop/mtlxstandard_surface specular_anisotropy, vop/mtlxstandard_surface specular_rotation", "Stretches the highlight; the rotation turns it."),
    Row("change color; change colour; material color; material colour; paint color; paint colour; base color; base colour; repaint", "vop/mtlxstandard_surface base_color",
        "Red, green and blue from 0 to 1."),
    Row("cutout; opacity; leaf cutout; alpha texture; fade out object; half transparent", "vop/mtlxstandard_surface opacity", "Black is gone, white is solid. Plug the leaf's mask in."),
    Row("bumpy surface/material/look/looks/add/more/less/fake; normal texture; normalmap; normal map", "vop/mtlxnormalmap scale, vop/mtlxbump scale, vop/mtlximage file",
        "Normal map for a blue-purple picture, bump for a grey one. The picture's color space is raw."),
    Row("displacement; displace; real bumps; silhouette flat", "vop/mtlxdisplacement scale, lop/karmarendersettings dicingqualityscale", "Scale is the height in scene units."),
    Row("texture add/put/plug/load/apply/use/file/wire; wire base;  image onto; picture onto; texture color; texture onto; wood texture; udim; tiles texture; texture split/tiles",
        "vop/mtlximage file, vop/mtlxstandard_surface base_color", "For tiles write <UDIM> in the file name in place of 1001."),
    Row("texture washed; color washed; colour washed; texture dark; color space; colour space; colorspace; srgb; texture pale; texture color wrong; texture colour wrong; washed out",
        "vop/mtlximage filecolorspace, " + _RENDER + " ocio_outputspace#", "sRGB texture for color pictures, raw for roughness, normal and height."),
    Row("texture big; texture repeat/repeats/repeating; pattern big; pattern rotate/turn; rotate grain; rotate texture; tiling; brick big; texture stretch/stretched", "vop/mtlxtiledimage uvtiling, vop/mtlxplace2d scale, sop/uvtransform s",
        "More tiling makes the pattern smaller."),
    Row("texture repetition/repeating/obvious; see texture repeat/repeating/repeats; see tiling/repeat/repeating; hex tiling; hextile; break repetition/tiling", "vop/mtlxhextiledimage file, vop/mtlxhextiledimage tiling, vop/kma_hextiled_texture file",
        "Hex tiling turns and shifts each tile, so the repeat no longer shows."),
    Row("projection cylindrical/cylinder/planar/flat/spherical; label stretched; project uvs; uv projection", "sop/uvproject projtype, sop/uvflatten method", "Pick the shape that is closest to the object, then Initialize."),
    Row("bake texture/ao/occlusion/curvature/normals/normal; bake down; bake into", "lop/karmatexturebaker picture, lop/karmatexturebaker bakemesh, lop/karmatexturebaker resolution", "Bakes onto the low res mesh's UVs."),
    Row("no uvs; without uvs; triplanar; without unwrapping", "vop/mtlxtriplanarprojection filex, vop/mtlxtriplanarprojection blend", "Projects the picture from three sides, so no UVs are needed."),
    Row("material assign/assigned/assignment/apply/give/put/bind/missing; object grey/gray; grey picture; gray picture; flat grey; flat gray; shader assign/apply/grey/stick/put/on",
        "lop/assignmaterial matspecpath#, lop/assignmaterial primpattern#, lop/materiallibrary geopath#", "The objects in Primitives, the material's path below it."),
    Row("material each different; color each different; colour each different; random color; random colour; vary material; varied color; slightly different color/colour/shade; each own color/colour/shade; identical color/colour; same color/colour",
        "vop/mtlxrandomcolor seed, lop/materialvariation primitives, lop/varymaterialassignment materials, sop/attribrandomize name", "Random color per object in the shader, or a random Cd on the pieces."),
    Row("tweak material; tweak rough; edit material; asset material; override material shot; change rough asset; material edit; inherited material", "lop/editmaterialproperties primpattern, lop/editmaterial matpath#",
        "Changes the material in this layer and leaves the asset alone."),
    Row("remove material; remove shader; strip shader/material; unassign; default material", "lop/unassignmaterial primpattern#", "Takes the assignment off, the material stays on the stage."),
    Row("round edge; rounded edge; edge sharp cg; bevel shader", "vop/kma_roundededge radius", "Rounds edges in the shading only, no geometry changes."),
    Row("clay render; clay view/look; ignore shader/shaders/material/materials; material override; grey shader all; disable material", _RENDER + " husk_disable_materials", "Renders everything without its materials."),
    # -- render quality ----------------------------------------------------------------------------------------------
    Row("noise picture; noise shadow; noise corner; noise light; noise reflection; noise interior; noise dark; noise final; noise clean/cleaner; picture clean/cleaner; sample; samples; render quality; firefly quality",
        _RENDER + " pathtracedsamples, " + _RENDER + " varianceaa_thresh, " + _RENDER + " denoiser", "Four times the samples halve the noise. A lower Noise Level works longer on noisy spots."),
    Row("noise only reflection; noise reflection", _RENDER + " reflectquality, " + _RENDER + " pathtracedsamples", "Quality 2 sends twice the rays, for reflections only."),
    Row("noise skin; skin material splotchy; splotchy; blotchy; sss noise; noise subsurface", _RENDER + " sssquality, " + _RENDER + " ssslimit", "Quality 2 sends twice the rays, for subsurface only."),
    Row("noise glass; noise refraction", _RENDER + " refractquality, " + _RENDER + " refractionlimit", "Quality 2 sends twice the rays, for refraction only."),
    Row("firefly; fireflies; bright dots; white dots; hot pixel; hot pixels; bright pixels; sparkles", _RENDER + " colorlimit, " + _RENDER + " colorlimitindirect",
        "Lower it, for example to 10 or 5, to clamp single bright pixels."),
    Row("denoise; denoiser; denoising; oidn", _RENDER + " denoiser, " + _RENDER + " denoise_aovs", "Pick a denoiser. It needs a fairly clean picture to keep detail."),
    Row("flicker picture; flickering; shimmer; shimmering; noise crawl; picture boiling", _RENDER + " pathtracedsamples, " + _RENDER + " varianceaa_thresh, " + _RENDER + " denoiser",
        "Raise the samples first. A denoiser on a noisy sequence flickers too."),
    Row("motion blur noise; blur noise", _RENDER + " samplesperpixel, " + _RENDER + " pathtracedsamples", "Blur needs more samples per pixel."),
    Row("render slow; image slow; frame forever/minutes/hours; frame takes long; preview render; draft; gpu; xpu; graphics card; engine", _RENDER + " engine, " + _RENDER + " pathtracedsamples, " + _RENDER + " resolution",
        "The xpu engine uses the graphics card. For tests, lower the samples and the resolution."),
    Row("resolution; 4k; 2k; uhd; 1080; half res; half size picture; picture size; render bigger; render big; hd", _RENDER + " resolution, lop/usdrender_rop res_scale", "Width and height in pixels."),
    Row("light bounce/bounces; more bounce/bounces; bounce limit; indirect light; global illumination; corner dark; diffuse limit; gi", _RENDER + " diffuselimit, " + _RENDER + " reflectionlimit, " + _RENDER + " refractionlimit",
        "The number of bounces for each kind. 2 to 4 diffuse bounces open up an interior."),
    Row("reflection black; mirror black; reflection black in mirror; mirror facing mirror; reflection missing", _RENDER + " reflectionlimit", "Two mirrors facing each other need 6 or more."),
    Row("caustic; caustics; light through glass; glass shadow", _RENDER + " causticsenable", "On, with more samples. It is slow and noisy."),
    Row("volume noise; smoke noise; cloud noise; smoke stepped/banding/stepping; volume grainy; smoke blocky render; volume banding; smoke render quality; cloud quality; volume step", _RENDER + " volumequality, " + _RENDER + " volumesteprate, " + _RENDER + " volumelimit",
        "A higher step rate gives finer steps. Volume Limit is the light's bounces inside."),
    Row("jagged edge; aliasing; aliased; stair edge; jaggies", _RENDER + " samplesperpixel, " + _RENDER + " pixelfiltersize", "More samples per pixel smooth the edges."),
    Row("faceted; polygon edge see; facets; blocky silhouette; displacement detail", _RENDER + " dicingqualityscale", "Higher cuts surfaces finer at render time."),
    Row("outline; cartoon; toon; comic", _RENDER + " outline_enable, lop/karmatoonshading outline_enable", "Draws lines on the edges."),
    Row("tonemap; tone map; highlight roll; filmic", _RENDER + " tonemap", "Changes the saved picture, so leave it off when the comp does it."),
    # -- output ------------------------------------------------------------------------------------------------------
    Row("picture folder; picture save/saved/saving/output/written/write/land/go; output name; output picture; file name picture; picture where",
        _RENDER + " picture, lop/usdrender_rop outputimage", "For example $HIP/render/$HIPNAME.$F4.exr. Keep $F4, or every frame overwrites the last."),
    Row("exr compression; file big disk; exr big; file size; image compress/compression/smaller; dwa", _RENDER + " image_exr_compression, " + _RENDER + " image_dwa_compression", "dwab makes the smallest files and loses a little; zips is lossless."),
    Row("time limit; frame limit minutes; cap frame; max time; frame minutes cap", "lop/usdrender_rop husk_dotimelimit, lop/usdrender_rop husk_timelimit", "In seconds. Switch on Time Limit first."),
    Row("frame range; range render; render frames; render whole sequence; render every frame; render animation; render all frames; render only frame",
        "lop/usdrender_rop trange, lop/usdrender_rop f", "Set Valid Frame Range to the range, then start, end and step."),
    Row("skip frames; resume render; already rendered; missing frames render", "lop/usdrender_rop husk_skip_existing_frames", "On: frames that are already on disk are left alone."),
    Row("which camera; render camera; camera render through; through camera; wrong camera", _RENDER + " camera, lop/usdrender_rop override_camera", "The camera's path on the stage, for example /cameras/camera1."),
    Row("cryptomatte; crypto; id pass; isolate object comp; comp isolate; matte each; mask each; separate object comp; mask comp; id matte; id mattes; mattes object; matte object comp", "lop/karmacryptomatte doprimcrypto, lop/karmacryptomatte dokindcrypto, " + _RENDER + " cryptomatte#",
        "Gives the comp a mask for every object, or every material."),
    Row("pass comp; pass render; separate pass; pass separate; beauty pass; split pass; pass diffuse/specular/reflection/reflections; pass add; extra pass; diffuse pass; reflection pass; specular pass", _RENDER + " beauty, lop/karmastandardrendervars beauty, lop/additionalrendervars sourceName#",
        "Switch on the passes under Karma Render Settings, Image Output, AOVs."),
    Row("ambient occlusion; ao pass; occlusion pass", _RENDER + " ambientocclusion, lop/karmastandardrendervars ambientocclusion", "Occlusion as a pass of its own."),
    Row("depth pass; z pass; zdepth; z-depth; depth channel; depth comp", _RENDER + " hitPz, lop/karmastandardrendervars hitPz", "Depth from the camera, in scene units."),
    Row("motion vector; motion vectors; motion pass; velocity pass", _RENDER + " motionvectors, lop/karmastandardrendervars motionvectors", "Switch motion blur off in the picture when the comp adds it."),
    Row("normal pass; normals pass; relight comp", _RENDER + " hitN, lop/karmastandardrendervars hitN", "Camera or world normals for relighting."),
    Row("light pass; light tag; key pass; light separate; light layer; key tag; each light comp; light group; light own; light split; light individually; per light",
        "lop/lpetag lpetag#, lop/lpetag primpattern#, " + _RENDER + " beautyperlpe", "Give each light a tag, then switch on Split per LPE Tag."),
    # -- what is in the picture --------------------------------------------------------------------------------------
    Row("shadow catcher; shadow only; only shadow; catch shadow; holdout; matte object; ground shadow plate; cut hole; shadow on plate; shadow floor invisible; shadow land photo; floor invisible", "lop/shadowcatcher primpattern, lop/rendergeometrysettings primpattern",
        "Shadow Catcher for ground that only shows shadows. Render Geometry Settings has the holdout for everything else."),
    Row("hide camera; camera hide; object hide shadow; hide reflection; object hide; see reflection only; not camera see; not camera wall; camera still shadow; camera still bounce; invisible camera; stay shadow; render visibility",
        "lop/rendergeometrysettings primpattern", "Set its Render Visibility: hidden from the camera, but still in shadows and reflections."),
    Row("hide object/tree/trees/car/thing/everything; hide ceiling/wall/walls/floor/roof/door; hide this/that/the/all; delete from stage; really gone; delete stage; remove object scene; delete prim; get rid; take out", "lop/prune primpattern#, lop/configureprimitive primpattern", "Takes the objects off the stage, nothing upstream changes."),
    Row("see light picture; light hide; see light camera; light shape see; hide light", "lop/karmaphysicalsky renderlightgeo, lop/light lighttype", "On the light, switch off Render Light Geometry under Karma."),
    Row("isolate; only work part; solo object; load only", "lop/isolatescene primpattern, lop/configurestage populatepattern", "Everything else is left out until you switch it off."),
    # -- the scene around it ------------------------------------------------------------------------------------------
    Row("bring usd/model/asset/shed/file; load usd/asset/model; import usd/asset/model; reference; usd disk; asset disk; file into scene; without copying", "lop/reference filepath#, lop/assetreference filepath, lop/sublayer filepath#",
        "Reference for one asset under a path of its own. Sublayer to lay a whole file over the stage."),
    Row("sublayer; layer over; layer animation; file over; department layer; whole file top", "lop/sublayer filepath#", "The file's layers go into this stage as they are."),
    Row("obj scene; obj level; import objects; whole obj; objects solaris", "lop/sceneimport objects, lop/sceneimport objdestpath", "Brings objects, lights and cameras from /obj onto the stage."),
    Row("sop into lops/solaris/stage; geometry into lops/solaris/stage; geometry onto stage; bring sop", "lop/sopimport soppath, lop/sopimport primpath", "The SOP's path."),
    Row("switch version/variant; variant pick/choose/set/select; blue version; red version; different version; other version; which variant", "lop/setvariant variantset#, lop/setvariant variantname#", "The set's name, then the variant in it."),
    Row("create variant; make variant; add variant; variants set up; variant set up; flip between; swap between; switch between; several versions", "lop/addvariant variantset, lop/addvariant variantname, lop/setvariant variantname#", "Add Variant makes the set, Set Variant picks one from it."),
    Row("move to/left/right/up/down/bit/back/forward/closer; floating; sit on; place on; rotate object; scale object/down/up; towering; too tall object", "lop/xform t, lop/xform r, lop/xform scale, lop/matchsize primpattern",
        "Name what moves in Primitives. Match Size sets things onto each other. For geometry in SOPs it is sop/xform."),
    Row("dozen; row of; copies; copy row; duplicate; many same; several copies", "lop/duplicate ncy, sop/copytopoints targetgroup", "Total Number is how many, the transform is the step between them."),
    Row("scatter object/objects/trees/rocks/leaves/stones/props; scatter over/across ground/floor/table/lawn/board; thousands trees/rocks/objects/instances; sprinkle; fill with trees; instances", "lop/scatterinstances scattertargetgeometry, lop/pointinstancer primpath, sop/scatter npts, sop/copytopoints pack",
        "Instances keep thousands of copies light."),
    Row("start frames later/earlier; animation later/earlier; offset animation; offset time; time offset; delay animation; shift animation", "lop/sublayer timeoffset#, lop/reference timeoffset#, lop/timeshift frame", "In frames."),
    Row("hold frame; freeze; freeze frame; hold scene; stop time", "lop/timeshift frame", "Take the expression off the frame and type the number."),
    Row("frame range usd/stage/layer/scene/shot; fps; frames per second; start end frame", "lop/configurelayer starttime, lop/configurelayer endtime, lop/configurelayer framespersecond", "Switch on the Set toggle beside each."),
    Row("acescg; render space; working space; rendering color space; aces render", _RENDER + " outputcs, " + _RENDER + " dooutputcs, vop/mtlximage filecolorspace", "Karma renders in the OCIO config's scene linear space. Textures are converted by their File Color Space."),
    Row("boxes viewport; bounding box; show boxes; viewport slow/heavy; heavy viewport; viewport crawling; proxy viewport; draw mode", "lop/drawmode drawmode, lop/configureprimitive purpose, lop/configurestage unloadpattern", "Bounds draws a box in the viewport only, the render stays full."),
    Row("write usd; save usd; export usd; usd out; write stage; one usd; usd disk write", "lop/usd_rop lopoutput, lop/usd_rop savestyle", "Flatten in Save Style puts everything into one file."),
    Row("save recalculating/recomputing; stop recalculating; cache scrub; scrub slow; recook", "lop/cache behavior, sop/filecache file, lop/filecache file", "Cache keeps frames in memory, File Cache writes them to disk."),
)


def _class_stems() -> Dict[str, FrozenSet[str]]:
    return {name: frozenset(_stems(words)) for name, words in SAME.items()}


_CLASSES = _class_stems()


def _word(word: str) -> FrozenSet[str]:
    """The stems that count as this word of a phrase."""
    return frozenset().union(*(_CLASSES.get(w) or (frozenset([w]) if "-" in w else _said(w)) for w in word.split("/")))


def _said(text: str) -> FrozenSet[str]:
    """The stems of a request, and the few words _stems leaves out, such as "4k" and "f-stop"."""
    text = text.lower()
    return frozenset(_stems(text)) | frozenset(re.findall(r"\d+k\b|\b1080\b|\b[a-z]+-[a-z]+\b", text))


_PHRASES = [(row, [[_word(w) for w in phrase.split()] for phrase in row.asked.split(";")]) for row in ROWS]


#: With one of these a few words are a request too: "denoise it", "use XPU". Without, "light intensity" stays a search.
_ASKING = frozenset("it this that these use set make need want give turn switch add please help too more less half go put get remove hide kill fix why how "
                    "can can't move point rotate scale open push pull bring load bake split cut cap dutch strip shuffle stop keep".split())
#: The artist means a node, so its parameters are the answer.
_NODE_WORDS = frozenset("node nodes sop sops lop lops vop vops dop dops cop cops top tops chop chops rop rops parm parameter parameters vex".split())


#: Another subject's words. Its page answers better than a light or a camera that happens to share a word with it.
_ELSEWHERE = _said("terrain heightfield mountain mountainside hillside slope slopes erosion splash waterfall explode explosion shatter "
                   "skeleton rig rigged joint walk walking doll puppet muscle crowd cloth vellum simulation solver sort")


def is_asked(request: str) -> bool:
    """A request in the artist's words, and not a node's name or a few search words."""
    words = [w.strip("?!.,;:'\"") for w in request.lower().split()]
    if len(words) < 2 or _NODE_WORDS & set(words) or any("::" in w or "_" in w for w in words):
        return False
    if _ELSEWHERE & _said(request):
        return False
    return is_a_sentence(words) or bool(_ASKING & set(words))


def rows_for(request: str, most: int = 3) -> List[Row]:
    """The rows a request asks for. The longest phrase that is met decides, and rows met by several come first."""
    said = _said(request)
    found = []
    for at, (row, phrases) in enumerate(_PHRASES):
        met = [len(p) for p in phrases if all(said & word for word in p)]
        if met:
            found.append((-max(met), -len(met), at, row))
    found.sort(key=lambda f: f[:3])
    return [row for size, _, _, row in found if size == found[0][0]][:most]
