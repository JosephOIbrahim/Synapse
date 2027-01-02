"""What some nodes and parameters are for, in SYNAPSE's own words.

Houdini's names and labels don't always say it ("Upvec", "Oracle"), and an artist asks in other words.
These lines cover the nodes that lookups ask about most. They were written for SYNAPSE from names, ranges
and menus. SideFX's help is not a source for them: its text isn't ours to pass on.

One entry a row: node | parameter | what it does | more words that find it. The words are searched and
never shown. All are Solaris (lop) nodes, and a row covers every version of its node. An empty parameter is the node itself.
"""

from __future__ import annotations

import re
from typing import Dict, NamedTuple


class Note(NamedTuple):
    line: str
    words: str = ""


#: Nodes that have another node's parameters as well as their own.
_ALSO = {"distantlight": "light", "domelight": "light"}

_TABLE = """
light |  | Adds a light to the scene or edits lights that are there: rectangle, disk, sphere, cylinder or point. |
distantlight |  | Adds a light with parallel rays from far away, such as the sun. |
light | primpattern | Picks which existing lights this node edits. | target choose existing
light | primpath | Sets where the light sits in the USD scene hierarchy, including its name. | location usd outliner
light | createprims | Chooses between making a new light and changing one that already exists. | modify override new
light | initforedit | Loads an existing light's values so you can adjust from where it is now. | pull current
light | parentprimtype | Sets the USD type given to parent levels that have to be created. | xform scope ancestor container
light | lighttype | Switches the shape of the emitter, such as rectangle, disk, sphere or point. | area tube softbox
light | xn__xformOptransform_51a | Controls how this move combines with transforms already on the light. | stack combine xformop
light | xOrd | Chooses the order in which scale, rotation and translation are applied. | sequence srt trs
light | t | Moves the light in X, Y and Z. | position move place
light | r | Turns the light around X, Y and Z, in degrees. | orientation aim angle
light | s | Stretches or shrinks the light separately on each axis. | squash stretch nonuniform
light | scale | Resizes the light evenly on all axes with one number. | bigger smaller resize
light | p | Moves the center point that rotation and scaling happen around. | origin centre offset
light | pr | Tilts the pivot's axes, changing the directions you rotate and scale along. | axis tilted angled gimbal
light | lookatenable | Keeps the light aimed at a target point or object. | track target follow
light | lookatposition | The point the light aims at, or an offset from the object it aims at. | coordinates focus pointing
light | lookatprim | Picks a scene object for the light to aim at. | object track subject follow
light | upvec | Sets which direction counts as up while aiming, to control roll. | banking orientation horizon
light | twist | Rolls the light around its aiming direction. | roll spin tilt clocking
light | xn__inputsintensity_i0a | Multiplies the light's output in a straight, linear way. | power strength dimmer
light | xn__inputsexposure_vya | Brightens or dims in stops: each step of 1 doubles or halves the output. | brightness brighter ev
light | xn__inputsenableColorTemperature_omb | Tints the light from a Kelvin value, for natural warm or cool looks. | kelvin warm cool
light | xn__inputscolorTemperature_wcb | Sets warmth in Kelvin: low is orange, high is blue, once temperature is enabled. | kelvin tungsten daylight
light | xn__inputstexturefile_r3ah | Uses an image to color the emitted light, such as an HDRI. | hdri map exr
light | xn__inputsradius_mva | Sets the size of round shapes; bigger gives softer shadows. | softness size diameter
light | xn__inputswidth_zta | Sets how wide a rectangle light is; larger sources soften shadows. | size horizontal wide
light | xn__inputsheight_mva | Sets how tall a rectangle light is. | vertical tall upright
light | xn__inputslength_mva | Sets how long a cylinder light is. | tube strip long striplight
light | xn__inputsnormalize_i0a | Keeps total output steady when you resize the light, so only softness changes. | consistent energy wattage
light | xn__houdiniguidescale_s3a | Changes the size of the viewport helper drawing, not the lighting itself. | gizmo icon wireframe
light | xn__houdiniinviewermenu_16a | Lists the light in the viewport camera menu so you can look through it. | pov through aim
light | xn__lightfilters_lva | Connects filters that shape or modify what this light emits. | gobo blocker cookie
light | spotlightenable | Restricts the light to a cone, like a theatrical spot. | beam theatrical cone
light | xn__inputsshapingconesoftness_shbhe | Feathers the edge of the spotlight cone. | feather edge falloff
light | barndoorleft | Closes a flap that trims light from the left side. | flag mask crop
light | barndoorright | Closes a flap that trims light from the right side. | flag mask crop cut
light | barndoortop | Closes a flap that trims light from the top. | cutter upper shade
light | barndoorbottom | Closes a flap that trims light from the bottom. | cutter lower shade
light | focusenable | Turns on controls that concentrate output toward the direction the light faces. | narrow directional tighten
light | xn__inputsshapingfocusTint_wcbh | Colors the off-axis part of a focused light. | fringe edge colour
light | xn__inputsshapingiesnormalize_shbhd | Keeps an IES profile from changing overall power, so it only changes the shape. | photometric energy wattage lumens
light | xn__inputsshapingiesangleScale_fjbhd | Widens or narrows the spread of an IES light profile. | photometric spread fixture distribution
light | xn__inputsshadowenable_e5ag | Turns this light's shadows on or off. | shadows shadowless cast
light | sample_behavior | Chooses whether one frame or a whole frame range gets written for the light. | animation bake moving
light | sample_shutterrange | Sets the span around each frame where motion is sampled. | blur timing exposure
light | upvecmethod | Chooses which axis counts as up when the light aims at a target. | roll flip aim
light | geometry | Picks the mesh that gives off light when using a geometry light. | emitter neon shape
light | xn__inputsdiffuse_8wa | Scales how much this light affects matte shading; zero removes it. | lambert fill contribution
light | xn__inputsspecular_vya | Scales how strongly this light shows in highlights and reflections. | shine glint hotspot
light | barndoorleftedge | Softens the cut made by the left flap. | feather blur falloff
light | barndoorrightedge | Softens the cut made by the right flap. | feather blur falloff
light | barndoortopedge | Softens the cut made by the upper flap. | feather blur falloff
light | barndoorbottomedge | Softens the cut made by the lower flap. | feather blur falloff
light | iesenable | Shapes the beam with a measured profile from a real lamp fixture. | photometric manufacturer pattern
domelight |  | Adds a light that surrounds the scene, usually with an HDRI image. |
domelight | portals | Guides dome sampling through openings like windows to cut interior noise. | interior window noisy
domelight | poleAxis | Chooses which direction is the dome's top, to stand an environment map upright. | hdri sideways orientation
karmarendersettings |  | Holds the settings of a Karma render: camera, resolution, samples, output picture and AOVs. |
karmarendersettings | primpath | Sets where the render settings are stored in the USD scene. | location usd outliner hierarchy
karmarendersettings | picture | Sets the file path and name of the rendered image. | save filename folder
karmarendersettings | res_mode | Chooses whether you type both image dimensions or one is worked out for you. | aspect auto height
karmarendersettings | resolution | Sets the output image size in pixels, width and height. | size dimensions hd
karmarendersettings | engine | Which Karma renders: CPU on the processor alone, XPU on the graphics card too. | gpu
karmarendersettings | samplesperpixel | Rays per pixel when the engine is CPU. More give a cleaner, slower render. | noise quality
karmarendersettings | pathtracedsamples | Rays per pixel when the engine is XPU. More give a cleaner, slower render. | noise quality
karmarendersettings | varianceaa_minsamples | Sets the fewest secondary samples used, a floor that helps fight noise. | noise grain bounce
karmarendersettings | russianroulette_cutoff | Sets how many bounces pass before weak rays may be randomly ended early. | termination bounces kill
karmarendersettings | enabledof | Lets the camera's aperture and focus distance blur what is out of focus. | dof bokeh defocus
karmarendersettings | vblur | Blurs moving geometry using its velocity, useful when point counts change. | fluid debris particles
karmarendersettings | geosamples | Sets how many shape snapshots across the shutter are used for motion blur. | deformation curved smooth
karmarendersettings | point_style | Chooses the shape that points are drawn as in the render. | particles discs dots
karmarendersettings | curve_style | Chooses how curves look in the render, such as rounded strands. | hair fur ribbon
karmarendersettings | existingvars | Picks which AOVs already in the scene get written out. | passes include aov
karmarendersettings | importsecondaryinputvars | Brings in AOV definitions from the node's second input. | wire wired upstream merge
karmarendersettings | pixelfilter | Chooses how samples are blended into pixels, trading sharpness for smoothness. | antialiasing sharp aliasing
karmarendersettings | splitrendervars | Writes AOVs as separate outputs instead of one combined product. | individual files layered
karmarendersettings | outputcs | Sets the color space of the built-in passes when they are written. | aces linear srgb
karmarendersettings | beauty | Outputs the final combined image. | rgb main combined
karmarendersettings | beautyunshadowed | Outputs the image as it would look without shadows, handy in comp. | shadowless compositing noshadow
karmarendersettings | directdiffuse | Outputs matte light that arrives straight from light sources. | lighting lambert keylight
karmarendersettings | indirectdiffuse | Outputs matte light bounced off other surfaces. | gi bounce bounced global
karmarendersettings | albedo | Outputs surface base color without lighting. | flat unlit diffuse
karmarendersettings | hitPz | Outputs each pixel's distance from the camera, for fog or defocus in comp. | zdepth z distance
karmarendersettings | hitN | Outputs shading normals as an image, useful for relighting in comp. | normals relight shading
karmarendersettings | hitNg | Outputs the raw face normals, ignoring smoothing. | normals faceted flat
karmarendersettings | velocity | Outputs how fast surfaces move in 3D. For blur in comp, use Motion Vectors. | speed movement
karmarendersettings | name# | Names this extra AOV. | custom pass aov
karmarendersettings | dataType# | Sets what kind of value the AOV stores, such as color, float or vector. | format custom precision vector
karmarendersettings | sourceName# | Says which primvar, light path expression or built-in feeds the AOV. | attribute feed input
karmarendersettings | sourceType# | Says whether the AOV comes from a raw value, primvar, light path or built-in. | attribute origin kind
karmarendersettings | denoiser | Picks a filter that cleans noise from the finished image, or none. | grain clean oidn
karmarendersettings | denoise_aovs | Lists which image layers the denoiser cleans. | planes which select
karmarendersettings | denoise_separate_aovs | Keeps the noisy originals and writes cleaned copies alongside them. | raw keep noisy original
karmarendersettings | denoise_cpu_only | Runs denoising on the processor, leaving the graphics card free. | gpu memory vram
karmarendersettings | tonemap_aovs | Lists which image layers get tone mapping. | highlights rolloff hdr
karmarendersettings | ocio_outputspace# | Sets the target color space for this OCIO conversion. | colour aces transform
karmarendersettings | aspectRatioConformPolicy | Decides what gives when the image shape and camera shape don't match. | crop stretch letterbox
karmarendersettings | metadata_type_# | Sets whether this custom image metadata is text, a number or a color. | exr header tag
karmarendersettings | dcmfilename | Sets where the deep camera map file is written. | save path compositing
karmarendersettings | dcmvars | Picks which AOVs are stored in the deep camera map. | holdout layers include
karmarendersettings | oracle | Chooses adaptive sampling that follows noise, or the same effort everywhere. | adaptive noise convergence
karmarendersettings | oracle_minsamples | Sets the fewest primary samples per pixel before adaptive sampling may stop. | adaptive floor aliasing
karmarendersettings | outputcheckpoint | Saves partial render state so an interrupted render can be resumed. | resume crash restart
karmarendersettings | productName | Sets the file path for the saved checkpoint. | resume restart path
karmarendersettings | abortnogpudevice | Stops the render if no usable graphics card is found, rather than carrying on. | fail abort fallback
karmarendersettings | diffusecomponents | Lists the shader labels that count as diffuse, for limits and AOVs. | bsdf lpe lambert
karmarendersettings | refractcomponents | Lists the shader labels that count as refraction, for limits and AOVs. | transmission glass lpe
karmarendersettings | renderproductsparentprimpath | Sets where the output image definitions are kept in the USD scene. | location hierarchy outliner
karmarendersettings | rendervarsparentprimpath | Sets where the AOV definitions are kept in the USD scene. | location passes outliner
karmarendersettings | camera | Picks which camera the image is rendered through. | view shot pov
karmarendersettings | varianceaa_maxsamples | Caps secondary rays per sample; higher can clean noise but renders longer. | grain quality noisy
karmarendersettings | diffusequality | Higher spends more rays on bounced matte light, reducing its noise. | gi grain indirect
karmarendersettings | reflectquality | Higher cleans up noisy reflections, at more render time. | glossy grain mirror
karmarendersettings | refractquality | Higher cleans up noise seen through glass and liquids. | transmission grain water
karmarendersettings | volumequality | Higher cleans up noisy bounced light in smoke and clouds. | pyro fog grain
karmarendersettings | sssquality | Higher cleans up grain in skin, wax and other translucent surfaces. | subsurface scattering noisy
karmarendersettings | light_sampling_quality | Higher spends more effort picking lights, reducing noisy direct lighting. | shadows grain many
karmarendersettings | volumesteprate | Higher samples smoke more finely for more detail, but renders slower. | pyro fog
karmarendersettings | diffuselimit | Sets how many times light bounces between matte surfaces; more fills shadows. | gi depth indirect
karmarendersettings | reflectionlimit | Sets how many reflections within reflections are traced; more shows deeper. | mirror depth bounces
karmarendersettings | refractionlimit | Sets how many glass surfaces rays pass through; raise it if glass goes black. | transmission depth bounces
karmarendersettings | volumelimit | Sets how many times light bounces inside volumes; more brightens dense clouds. | smoke scattering multiple
karmarendersettings | colorlimit | Clamps very bright samples; lower removes fireflies but dulls highlights. | clamp hot speckles
karmarendersettings | colorlimitindlinked | Uses one brightness clamp for both direct and bounced light. | linked fireflies same
karmarendersettings | colorlimitindirect | Clamps bright bounced light; lower removes fireflies but loses some energy. | clamp speckles gi
karmarendersettings | mblur | Chooses whether objects motion blur unless told otherwise, or only when asked. | streak default moving
karmarendersettings | xformsamples | More snapshots make spinning or curving object motion blur more accurately. | smooth arc rotation
karmarendersettings | blurstyle | Chooses straight or rotating blur paths for moving objects. | spin wheels propeller
karmarendersettings | instance_vblur | Chooses whether copies blur using their velocity. | scatter particles duplicates
karmarendersettings | instance_samples | Sets how many motion snapshots copies get; more follows curved paths better. | scatter duplicates smooth
karmarendersettings | volumevblurscale | Scales motion streaks on volumes; higher is longer. | pyro smoke trails
karmarendersettings | husk_disable_materials | Renders without the scene's shaders, only in renders to disk through husk. | clay grey override
karmarendersettings | husk_disable_lights | Ignores the scene's lights, only in renders to disk through husk. | unlit turn off
karmarendersettings | truedisplace | Chooses real surface displacement, a cheaper bump look, or neither. | height relief detail
karmarendersettings | curve_basis | Forces how curve points are interpolated, such as straight or smooth. | hair linear spline
karmarendersettings | cull_backface | Skips surfaces facing away from the viewer. | backside single sided
karmarendersettings | causticsenable | Allows focused light patterns, like those from glass and water. | pool ripples refraction
karmarendersettings | causticsroughnessclamp | Higher softens caustic patterns to cut their noise. | fireflies blur glass
karmarendersettings | raybias | Nudges rays off surfaces; raise to fix speckles, too high detaches shadows. | acne artifacts epsilon
karmarendersettings | dicingcamera | Picks the camera used to decide how finely geometry is subdivided. | tessellation detail lock
karmarendersettings | offscreenquality | Sets detail for geometry outside the frame; lower saves memory. | offcamera tessellation optimize
karmarendersettings | dicingqualityscale | Higher subdivides surfaces more finely; lower saves memory. | tessellation smooth facets
karmarendersettings | importsecondaryproducts | Brings in output image definitions from the node's second input. | wired merge upstream
karmarendersettings | pixelfilterscale | Widens the blending area of each pixel; higher is softer, lower is sharper. | blur antialiasing crisp
karmarendersettings | lpeaovlimit | Warns when light tags would make more separate passes than this. | light groups many
karmarendersettings | doomitlpes | Leaves chosen light tags out of the per-tag passes. | exclude skip groups
karmarendersettings | omitlpes | Lists the light tags to leave out of the per-tag passes. | exclude skip names
karmarendersettings | channel_lower_rgb | Names image channels r, g, b in small letters for tools that expect that. | nuke compositing naming
karmarendersettings | beautyperlpe | Writes a separate final image for each light tag, for relighting in comp. | groups mix keyfill
karmarendersettings | combineddiffuse | Outputs all matte lighting, direct and bounced, as one pass. | lambert aov total
karmarendersettings | combineddiffuseunshadowed | Outputs all matte lighting as if nothing cast shadows. | shadowless aov comp
karmarendersettings | directdiffuseunshadowed | Outputs matte light straight from lamps, ignoring shadows. | shadowless aov comp
karmarendersettings | indirectdiffuseunshadowed | Outputs bounced matte light, ignoring shadows. | shadowless gi aov
karmarendersettings | combinedglossyreflection | Outputs all shiny reflections, direct and bounced, as one pass. | specular aov total
karmarendersettings | directglossyreflection | Outputs highlights that come straight from light sources. | specular aov shine
karmarendersettings | indirectglossyreflection | Outputs reflections of other objects in shiny surfaces. | specular mirror aov
karmarendersettings | glossytransmission | Outputs what is seen through glass-like surfaces as its own pass. | refraction water aov
karmarendersettings | coat | Outputs the clear top layer's shine as a separate pass. | clearcoat varnish lacquer
karmarendersettings | combinedemission | Outputs all light from glowing things as one pass. | emissive incandescent aov
karmarendersettings | visiblelights | Outputs lights that the camera sees directly, on their own pass. | lamps bulbs aov
karmarendersettings | combinedvolume | Outputs all volume lighting as one pass. | smoke fog pyro
karmarendersettings | directvolume | Outputs volume lighting that comes straight from light sources. | smoke fog keylight
karmarendersettings | indirectvolume | Outputs bounced light picked up inside volumes. | smoke fog scattering
karmarendersettings | sss | Outputs the soft light glowing through skin or wax as its own pass. | subsurface translucency aov
karmarendersettings | ambientocclusion | Outputs soft contact shading in creases and corners, for comp. | ao crevice dirt
karmarendersettings | hitP | Outputs each pixel's 3D position in the scene, for relighting or mattes. | pworld point comp
karmarendersettings | hitPfilter | Chooses how samples merge in this pass, such as averaging or taking the closest. | filtering edges antialias
karmarendersettings | hitP_camera | Outputs each pixel's 3D position measured from the camera. | position point comp
karmarendersettings | hitN_facingratio | Outputs how directly surfaces face the camera, handy for rim effects. | fresnel edge falloff
karmarendersettings | hitNg_facingratio | Outputs the same facing value using raw face angles, ignoring smoothing. | fresnel faceted edge
karmarendersettings | motionvectors | Outputs how far pixels move, so blur can be added in comp. | velocity speed reelsmart
karmarendersettings | format# | Sets the number precision this pass is saved with. | bitdepth half float16
karmarendersettings | cryptomatte# | Makes automatic ID mattes for picking objects or materials in comp. | masks isolate selection
karmarendersettings | cryptomatterank# | Sets how many IDs one pixel can hold; raise for dense hair or motion blur. | layers levels edges
karmarendersettings | cryptomattesidecar# | Writes the matte name list to a separate file instead of only the image. | json sidecar crypto
karmarendersettings | holdout_shadows | Puts shadows caught by holdout objects into the final image. | matte catch composite
karmarendersettings | cop_createaovs | Adds the extra passes your compositing filters need without manual setup. | auto copernicus post
karmarendersettings | denoise_usealbedo | Gives the denoiser surface color so textures stay crisp. | basecolor detail preserve
karmarendersettings | denoise_useN | Gives the denoiser surface normals so edges and bumps stay crisp. | detail preserve geometry
karmarendersettings | tonemap | Compresses bright values into a viewable range with a chosen look, or none. | filmic highlights hdr
karmarendersettings | tonemap_toe | Shapes how the tone curve treats the darks. | shadows blacks crush
karmarendersettings | tonemap_shoulder | Shapes how the tone curve rolls off the highlights. | whites clipping brights
karmarendersettings | tonemap_slope | Sets the steepness of the tone curve's middle, which reads as contrast. | midtones punch gamma
karmarendersettings | ocio_planes# | Lists which image layers this color conversion applies to. | aov ocio select
karmarendersettings | ocio_inputspace# | Says what color space the layers start in before conversion. | colour source aces
karmarendersettings | ocio_looks# | Applies named grading looks from your color config during conversion. | lut grade style
karmarendersettings | dataWindowNDC | Renders only part of the frame, or past its edges for overscan. | crop region border
karmarendersettings | pixelAspectRatio | Sets how wide each pixel is compared with its height, for anamorphic delivery. | squeeze nonsquare stretched
karmarendersettings | image_artist | Records the artist's name inside the saved image file. | credit author exr
karmarendersettings | image_comment | Stores a note inside the saved image file. | annotation header exr
karmarendersettings | image_hostname | Records a computer name inside the saved image file. | machine workstation exr
karmarendersettings | image_exr_compression | Chooses how EXR files are squeezed, trading file size, speed and quality. | smaller disk lossless
karmarendersettings | metadata_key_# | Names a custom tag written into the image header. | exr field annotation
karmarendersettings | dcm | Also writes a deep file that stores transparency through depth. | holdout volumes compositing
karmarendersettings | dcmofsize | Stores deep transparency as one value or with separate colors. | tinted opacity shadows
karmarendersettings | setlayerrendersettings | Makes these the settings a renderer picks up by default from this file. | active husk primary
karmarendersettings | oracle_plane | Lists which image layers are checked for noise by adaptive sampling. | aov convergence watch
karmarendersettings | oracle_variance | Lower keeps sampling until the image is cleaner, so renders take longer. | noise adaptive quality
karmarendersettings | oracle_ociomode | Judges noise after a color transform, so it matches what you view. | adaptive perceptual lut
karmarendersettings | oracle_ociodisplay | Names the screen type used when judging noise through a color transform. | monitor ocio srgb
karmarendersettings | oracle_ocioview | Names the view transform used when judging noise. | lut ocio aces
karmarendersettings | oracle_ociocolorspace | Names the color space used when judging noise. | ocio linear acescg
karmarendersettings | varianceaa_thresh | Lower values ask for more secondary rays, up to the maximum, against noise. | grain adaptive quality
karmarendersettings | savefrequency | Sets how often progress is saved during a render. | checkpoint interval autosave
karmarendersettings | resume | Continues from saved progress instead of starting over. | restart interrupted recover
karmarendersettings | imagemode | Chooses between refining the whole frame at once or finishing it tile by tile. | preview refinement buckets
karmarendersettings | bucketsize | Sets the size of the square tiles rendered at a time. | squares chunks pixels
karmarendersettings | bucketorder | Chooses where rendering starts and how tiles spread across the frame. | center sequence preview
karmarendersettings | usecacheratio | Chooses whether the texture and geometry cache is a fixed size or share of RAM. | memory budget mode
karmarendersettings | cacheratio | Sets the share of RAM the cache may use; higher can speed up heavy scenes. | textures budget swapping
karmarendersettings | abortmissingtexture | Stops the render when a texture file can't be found, instead of carrying on. | abort fail broken
karmarendersettings | exportcomponents | Lists which shading parts can be output as separate passes. | lobes lpe breakdown
karmarendersettings | volumecomponents | Lists the shader labels that count as volume, for limits and AOVs. | smoke lpe bsdf
karmarendersettings | ssscomponents | Lists the shader labels that count as subsurface, for limits and AOVs. | skin lpe bsdf
sopcreate |  | Builds geometry with SOPs inside this node and brings it into the USD scene. |
sopcreate | asreference | Brings the geometry in through a USD payload or reference instead of directly. | external arc link
sopcreate | copycontents | Chooses how the SOP geometry's layer is combined with the incoming layers. | merge composition layering
sopcreate | adjustxformsforinput | Compensates for parent transforms so geometry doesn't get moved twice. | double offset compensate
sopcreate | bindmaterials | Controls whether materials are assigned to the imported geometry. | shader assignment apply
sopcreate | reftype | Chooses the kind of USD arc used, such as a reference or a payload. | composition deferred arc
sopcreate | refprim | Picks which prim from the SOP layer gets referenced. | target root source
sopcreate | primpath | Where the reference goes in the USD scene; only used with Load As Reference on. | location outliner destination
sopcreate | pathprefix | The root prim path your geometry goes under, unless it has a full path itself. $OS is this node's name. |
sopcreate | instanceable | Marks it so identical copies can share data and save memory. | instancing lightweight duplicates
sopcreate | parentprimkind | Sets the USD kind given to parent prims that have to be created. | model hierarchy tag
sopcreate | parentprimtype | Sets the USD type given to parent prims that have to be created. | xform scope ancestor
sopcreate | showlopstage | Lets you see the Solaris scene for reference while modeling inside. | context ghost set
sopcreate | group | Imports only the geometry in the named group. | subset filter only
sopcreate | grouptype | Says whether the import group is made of primitives or points. | component selection mode
sopcreate | savepath | Sets the USD file this geometry's layer is written to on export. | disk usda cache
sopcreate | primpattern | Picks which prims the transform controls move. | target affect select
sopcreate | xforminworldspace | Moves along world axes instead of the object's local ones. | global local axes
sopcreate | xOrd | Chooses the order in which scale, rotation and translation are applied. | sequence srt trs
sopcreate | t | Moves what you built in X, Y and Z. | position move offset
sopcreate | r | Turns what you built, in degrees. | orientation turn angle
sopcreate | s | Stretches or shrinks the geometry separately on each axis. | squash stretch nonuniform
sopcreate | scale | Resizes the geometry evenly on all axes. | bigger smaller shrink
sopcreate | p | Moves the center point that rotation and scaling happen around. | origin centre rotate
sopcreate | pr | Tilts the axes used for rotating and scaling. | axis tilted angled
sopcreate | otherprimhandling | Chooses between defining new prims and layering overrides onto existing ones. | over def override
sopcreate | packedhandling | Chooses how packed geometry arrives: instances, xforms or unpacked. | instancing copies scatter
sopcreate | nurbscurvehandling | Chooses how NURBS curves are converted, or kept as NURBS. | spline basiscurves bezier guides
sopcreate | nurbssurfhandling | Turns NURBS surfaces into polygon meshes or keeps them as patches. | polygons tessellate patches
sopcreate | kindschema | Sets how USD model kinds are tagged, for selection and asset structure. | assembly component hierarchy
sopcreate | enable_pathattr | Lets you name the attributes that place each piece in the USD hierarchy. | naming outliner structure
sopcreate | pathattr | Names the attributes read to build the USD hierarchy. | naming split structure
sopcreate | enable_prefixabsolutepaths | Lets you choose whether full paths get the prefix too. | nest under slash
sopcreate | usexformcommonapi | Writes plain move, turn and size values that other apps read more easily. | compatibility interchange export
sopcreate | setdefaultprim | Marks the prim that others get when they reference this file. | entry defaultprim root
sopcreate | topologyhandling | Says whether mesh connectivity changes over time, stays fixed or is skipped. | deforming changing animation
sopcreate | attribs | Chooses which geometry attributes are carried into USD. | primvars include exclude
sopcreate | scalarconstantattribs | Lists attributes to store once for the whole prim instead of per element. | constant detail uniform
sopcreate | boolattribs | Lists attributes to write as true or false values. | flag bool onoff
sopcreate | partitionattribs | Splits meshes into face subsets based on these attributes. | geomsubset material split
sopcreate | translateuvtost | Renames uv to st, the name many USD shaders look for. Karma reads uv as well. | texcoords textures missing
sopcreate | fillmaterials | Fills the material list for you from the paths on the geometry. | automatic populate generate
sopcreate | matpath# | Says where this material should live in the USD scene. | shader location library
sopcreate | geopath# | Says which geometry gets this material. | assign mesh surface
sopcreate | refprimpath | Names the exact prim to pull in when referencing a specific one. | target source choose
sopcreate | rootusexformcommonapi | Writes the top transform in the simple form that other apps expect. | compatibility interchange export
sopcreate | shear | Slants the geometry so right angles lean over. | skew slant distort
sopcreate | packedusdhandling | Chooses what to do with packed USD pieces: skip, move, or also update attributes. | override unpack instances
sopcreate | defineonlyleafprims | Creates only the end prims as new, leaving parents as overrides. | over def hierarchy
sopcreate | prefixabsolutepaths | Also nests geometry with a full path of its own under Import Path Prefix. | slash prepend attribute
sopcreate | heightfieldconvert | Brings terrain in as polygons instead of as a volume. | landscape ground heightmap
sopcreate | polygonsassubd | Renders the mesh smoothed as a subdivision surface. | catmull smooth rounded
sopcreate | subdgroup | Names which polygons get smoothed as subdivision surfaces. | catmull partial rounded
sopcreate | reversepolygons | Changes which way the points run around each face. | normals flip backwards inside
sopcreate | setmissingwidths | Gives points and curves a thickness when they have none; higher is fatter. | pscale hair radius
sopcreate | authortimesamples | Controls whether animation over time is written into USD. | moving static cache
sopcreate | indexattribs | Lists attributes stored as a shared value table to save space. | strings compact dedupe
sopcreate | constantattribs | Lists attributes saved as one array value on the whole prim. | detail global list
sopcreate | uintattribs | Lists attributes to write as positive-only whole numbers. | uint integer id
sopcreate | uint64attribs | Lists attributes to write as large positive whole numbers. | uint long id
sopcreate | assetpathattribs | Lists attributes holding file paths so USD treats them as files. | textures resolve strings
sopcreate | relationshipattribs | Lists attributes holding scene paths to turn into USD links. | targets connections pointers
sopcreate | staticattribs | Lists attributes written once without animation. | rest unchanging timeless
sopcreate | prefixpartitionsubsets | Starts each subset's name with the attribute it came from. | naming geomsubset label
sopcreate | subsetgroups | Picks which geometry groups become selectable face sets in USD. | geomsubset selections material
sopcreate | customattribs | Lists attributes written as custom USD properties rather than primvars. | metadata userdata pipeline
sopcreate | captureweighthandling | Chooses whether skinning weights convert for USD characters or for APEX. | rig deformation bones
sopcreate | matnode# | Picks the shader network to use as this material. | look surface builder
xform |  | Moves, turns or resizes objects that are already in the scene. |
xform | primpattern | Picks which objects this node moves. | target select prims
xform | xformdescription | Names the transform entry this node adds, so you can tell edits apart. | label suffix xformop
xform | xforminworldspace | Moves objects along world axes, regardless of their parents' transforms. | global local axes
xform | setabsolutexform | Replaces where objects were instead of adding to their existing transform. | override reset replace
xform | usexformcommonapi | Writes plain move, turn and size values that other apps read more easily. | compatibility interchange export
xform | xOrd | Chooses the order in which scale, rotation and translation are applied. | sequence srt trs
xform | t | Moves the chosen objects in X, Y and Z. | position move offset
xform | r | Rotates the chosen objects, in degrees. | orientation turn angle
xform | s | Stretches or shrinks objects separately on each axis. | squash stretch nonuniform
xform | scale | Resizes objects evenly on all axes. | bigger smaller shrink
xform | p | Moves the center point that rotation and scaling happen around. | origin centre rotate
xform | pr | Tilts the axes used for rotating and scaling. | axis tilted angled
camera |  | Adds a camera to the scene or edits cameras that are there. |
camera | primpattern | Picks which existing cameras this node edits. | target choose modify
camera | primpath | Sets where the camera sits in the USD scene hierarchy, including its name. | location outliner usd
camera | createprims | Chooses between making a new camera and changing one that already exists. | modify override new
camera | initforedit | Loads an existing camera's values so you can adjust from where it is now. | pull current
camera | primkind | Sets the USD model kind tag on the camera. | hierarchy tag assembly
camera | parentprimtype | Sets the USD type given to parent levels that have to be created. | xform scope ancestor
camera | xn__xformOptransform_51a | Controls how this move combines with transforms already on the camera. | stack combine operator
camera | xOrd | Chooses the order in which scale, rotation and translation are applied. | sequence srt trs
camera | t | Moves the camera in X, Y and Z. | position dolly truck
camera | r | Turns the camera around X, Y and Z, in degrees. | pan tilt orientation
camera | s | Scales the camera separately on each axis. | nonuniform squash stretch
camera | scale | Scales the camera evenly on all axes. | resize bigger smaller
camera | p | Moves the center point that rotation and scaling happen around. | orbit origin centre
camera | pr | Tilts the axes used for rotating and scaling. | axis tilted angled
camera | lookatenable | Keeps the camera pointed at a target point or object. | track target follow
camera | lookatposition | The point the camera points at, or an offset from the object it points at. | aim coordinates focus
camera | lookatprim | Picks a scene object for the camera to point at. | aim subject follow
camera | upvec | Sets which direction counts as up while aiming, to control roll. | banking horizon level
camera | twist | Rolls the camera around its viewing direction. | roll dutch canted
camera | xn__houdiniguidescale_s3a | Changes the size of the camera's viewport drawing without altering the shot. | gizmo icon wireframe
camera | xn__houdiniinviewermenu_16a | Lists the camera in the viewport's camera menu for quick switching. | dropdown select pov
camera | sample_behavior | Chooses whether one frame or a whole frame range gets written for the camera. | animation bake moving
camera | sample_shutterrange | Sets when the shutter opens and closes around the frame; wider means more blur. | exposure streak timing
camera | shear | Slants the transform so right angles lean over. | skew slant distort
camera | upvecmethod | Chooses which axis counts as up when the camera aims at a target. | roll horizon flip
camera | projection | Switches between normal perspective and a flat view with no foreshortening. | ortho isometric parallel
camera | clippingRange | Sets the nearest and farthest distances the camera can see. | near far cutoff
camera | focalLength | Longer values zoom in and flatten depth; shorter values give a wider view. | lens punchin telephoto wide
camera | horizontalAperture | Sets the sensor width; bigger widens the view at the same lens length. | filmback fov format
camera | aspectratio | Sets the width-to-height shape of the camera frame. | widescreen scope framing
camera | horizontalApertureOffset | Slides the framing sideways without turning the camera. | lens shift reframe
camera | verticalApertureOffset | Slides the framing up or down without tilting the camera. | lens shift rise
camera | exposure | Brightens or darkens the picture in stops; higher is brighter. | brightness ev lighten
camera | xn__exposurefStop_bxa | Affects brightness like a lens iris; a higher number darkens. | aperture diaphragm photographic
camera | xn__exposureiso_1ta | Sets sensor sensitivity for brightness; higher is brighter. | film speed gain
camera | xn__exposureresponsivity_p8a | Scales how strongly the sensor responds to light; higher is brighter. | calibration gain camera
camera | xn__exposuretime_ova | Sets how long light is collected for brightness; longer is brighter. | shutter speed duration
assignmaterial |  | Puts materials on geometry, chosen by path, VEXpression or CVEX. |
assignmaterial | matspecmethod# | path takes the material you name in Material Path; vexpr and cvex pick one by code. |
assignmaterial | primpattern# | Picks which objects receive the material. | geometry target select
assignmaterial | ispathexpression# | Reads the selection text as USD's own path query language. | syntax collection matching
assignmaterial | matspecpath# | Picks which material gets applied to the chosen objects. | shader look apply
assignmaterial | matspeccvex# | Points to a shader network that chooses the material per object. | variation procedural script
assignmaterial | matspecvexpr# | Uses a VEX snippet to choose which material each object gets. | variation random code
assignmaterial | parmsovermethod# | Chooses whether to vary shader settings per object by script or snippet. | variation randomize tweak
assignmaterial | parmsovercvex# | Points to the network that computes per-object shader values. | variation randomize procedural
assignmaterial | parmsovervexpr# | Holds the VEX snippet that sets per-object shader values. | variation randomize color
assignmaterial | parmsoverexports# | Lists which computed values are passed on to the shader. | outputs filter expose
assignmaterial | matparentpath# | Sets the scene folder where materials made here are placed. | location library outliner
assignmaterial | matparenttype# | Sets the USD type for the material's parent if it must be created. | scope xform container
assignmaterial | geosubset# | Lets one mesh carry several materials, by making a face set for each. | polygons partial components
assignmaterial | bindpurpose# | Limits the assignment to final render or preview display, or both. | proxy viewport full
assignmaterial | bindstrength# | Decides whether this assignment beats ones set lower in the hierarchy. | override priority children
assignmaterial | bindmethod# | Assigns straight to each object, or once through a named set. | binding collections grouped
assignmaterial | bindcollectionexpand# | Lists child objects in the set too, not only the top ones. | expand hierarchy members
assignmaterial | bindpath# | Sets where the collection used for assignment is kept. | location set prim
assignmaterial | bindname# | Names the assignment collection so you can find or reuse it. | label set identify
materiallibrary |  | Turns shader networks into USD materials, and can assign them too. |
materiallibrary | genpreviewshaders | Builds simple stand-in shaders so materials show in other viewers. | usdpreviewsurface viewport export
materiallibrary | allowparmanim | Lets keyframed shader values change over time. | animated keys flicker
materiallibrary | referencerendervars | Hooks the materials' custom passes into the render outputs. | aov extra wire
materiallibrary | parentprimtype | Sets the USD type of the folders created above materials. | scope xform container
materiallibrary | matpathprefix | Sets the scene folder for materials, unless a material has a full path itself. | location root outliner
materiallibrary | matnet | Picks which network the shaders are gathered from. | source vop matnet
materiallibrary | fillmaterials | Adds an entry for each shader network it finds, saving manual setup. | populate automatic list
materiallibrary | matflag# | Picks up only shaders flagged as materials, skipping helper nodes. | filter purple ignore
materiallibrary | matnode# | Picks which shader network this entry turns into a USD material. | source matnet surface
materiallibrary | matpath# | Sets the material's name and place in the USD scene. | location outliner rename
materiallibrary | assign# | Also applies this material to objects, without a separate assign node. | bind apply mesh
materiallibrary | geopath# | Lists which objects receive this material. | mesh bind target
reference |  | Brings a USD file, or another branch of the network, into the scene as a reference or payload. |
reference | primpath | Sets where the loaded asset appears in the scene hierarchy. | location outliner destination
reference | createprims | Chooses between adding new prims and attaching the file to existing ones. | override make modify
reference | primcount | Sets how many prims are created to receive the reference. | copies duplicates number
reference | reftype | Loads as a reference or a payload; payloads can be unloaded to save memory. | deferred lightweight arc
reference | instanceable | Lets identical copies share data, saving memory with many duplicates. | instancing lightweight crowd
reference | refprim | Chooses which part of the file comes in: its default, a named one or auto. | root entry select
reference | refprimpath | Names the exact prim to bring in from the file. | target subtree choose
reference | parameterorder# | Chooses whether files or prim paths vary first when making many references. | multi ordering wildcard
reference | filepath# | Points to the file or files on disk to bring in. | asset usd import
reference | timeoffset# | Slides the loaded animation earlier or later. | retime delay shift
reference | timescale# | Stretches or compresses the timing of the loaded animation. | retime speed slowmo
reference | reload | Re-reads the files from disk to pick up changes. | refresh update latest
reference | primkind | Sets the USD model kind tag on the new prims. | component assembly hierarchy
reference | parentprimtype | Sets the USD type given to parent levels that have to be created. | xform scope ancestor
reference | handlemissingfiles | Chooses whether a missing file stops you, warns you or is ignored. | broken offline error
reference | preop | Can clear earlier references before adding new ones. | reset wipe replace
reference | refeditop | Sets whether new references override existing ones, yield to them or are removed. | strength priority layering
"""


def _read(table: str) -> Dict[str, Dict[str, Note]]:
    found: Dict[str, Dict[str, Note]] = {}
    for row in filter(None, table.splitlines()):
        node, parm, line, words = (row.split("|") + [""])[:4]
        found.setdefault(node.strip(), {})[parm.strip()] = Note(line.strip(), words.strip())
    return found


NOTES = _read(_TABLE)


def notes_for(context: str, ntype: str) -> Dict[str, Note]:
    """``{parameter: Note}`` for a node type of any version; ``""`` holds the node's own line.
    Only Solaris nodes have some so far, and a geometry Transform isn't the Solaris one."""
    if context != "lop":
        return {}
    node = re.sub(r"::[\d.]+$", "", ntype or "")
    return {**NOTES.get(_ALSO.get(node, ""), {}), **NOTES.get(node, {})}
