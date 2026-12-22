"""Draftsman card and provider-facing schema."""
from typing import Any
from pydantic import BaseModel, ConfigDict, Field
from cadenza_contracts.parameters import Relationships
from cadenza_contracts.profiles import ProfileDefinition
from cadenza_backend.agents.runtime.core import AgentCard
from cadenza_backend.agents.runtime.parameter_instructions import PARAMETER_INSTRUCTIONS
from cadenza_backend.agents.runtime.profile_instructions import PROFILE_INSTRUCTIONS
from cadenza_backend.agents.runtime.pattern_instructions import PATTERN_INSTRUCTIONS

class DraftedFeature(BaseModel):
    """What the model emits per feature — the contract's Feature minus the id."""

    model_config = ConfigDict(extra="ignore")

    kind: str
    name: str = ""
    operation: str = "add"
    parameters: dict[str, Any] = Field(default_factory=dict)
    placement: dict[str, Any] = Field(default_factory=dict)
    original_intent: str = ""


class DraftsmanOutput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    summary: str = ""
    features: list[DraftedFeature] = Field(default_factory=list)
    assumptions: list[dict[str, Any]] = Field(default_factory=list)
    needs_clarification: str | None = None
    relationships: dict[str, Any] | None = None


DRAFTSMAN_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {
            "type": "string",
            "description": "One sentence describing the proposed part and its real dimensions; not yet applied.",
        },
        "features": {
            "type": "array",
            "maxItems": 24,
            "description": "Features in BUILD ORDER. Additive stock first, cuts after.",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {
                        "type": "string",
                        "enum": [
                            "box", "cylinder", "hole", "gear", "cone", "sphere", "torus",
                            "edge_fillet", "edge_chamfer", "sketch", "profile", "linear_pattern",
                            "circular_pattern", "shell", "revolve", "loft", "extrude",
                            "threaded_hole", "fastener"
                        ]
                    },
                    "name": {
                        "type": "string",
                        "description": "Short human name, e.g. 'Base Plate' or 'Centre Hole'.",
                    },
                    "operation": {
                        "type": "string",
                        "enum": ["add", "subtract", "modify"],
                        "description": "Holes are subtract. Fillet, chamfer, shell are modify.",
                    },
                    "parameters": {
                        "type": "object",
                        "description": (
                            "Dimensions in MILLIMETRES. See SYSTEM PROMPT for feature-specific parameters."
                        ),
                        "properties": {
                            "length": {"type": "number"},
                            "width": {"type": "number"},
                            "height": {"type": "number"},
                            "diameter": {"type": "number"},
                            "through": {"type": "boolean"},
                            "depth": {"type": "number"},
                            "module": {
                                "type": "number",
                                "description": "Gear tooth size: mm of pitch diameter per tooth.",
                            },
                            "teeth": {
                                "type": "integer",
                                "minimum": 3,
                                "description": "Gear tooth count. A whole number.",
                            },
                            "pressure_angle_deg": {
                                "type": "number",
                                "description": "Gear pressure angle. Omit unless told; 20 is standard.",
                            },
                            "shift": {
                                "type": "number",
                                "description": "Gear profile shift in modules. Omit unless told; 0 is standard.",
                            },
                            "bottom_diameter": {"type": "number"},
                            "top_diameter": {"type": "number"},
                            "radius": {"type": "number"},
                            "major_diameter": {"type": "number"},
                            "minor_diameter": {"type": "number"},
                            "designation": {"type": "string"},
                            "pitch": {"type": "number"},
                            "head_type": {"type": "string", "enum": ["socket", "hex", "flat", "button"]},
                            "vertices": {
                                "type": "array",
                                "items": {
                                    "type": "array",
                                    "items": {"type": "number"},
                                    "minItems": 2,
                                    "maxItems": 2
                                },
                            },
                            "draft_angle": {"type": "number"},
                            "target_feature": {"type": "string"},
                            "count": {"type": "integer"},
                            "spacing": {"type": "number"},
                            "axis": {
                                "type": "array",
                                "items": {"type": "number"},
                                "minItems": 3,
                                "maxItems": 3
                            },
                            "sweep_angle": {"type": "number"},
                            "thickness": {"type": "number"},
                            "open_faces": {
                                "type": "array",
                                "items": {"type": "string"}
                            },
                            "angle": {"type": "number"},
                            "sections": {"type": "array"},
                            "amount": {"type": "number"},
                            "twist": {"type": "number"},
                            "taper": {"type": "number"},
                        },
                    },
                    "placement": {
                        "type": "object",
                        "description": "Where the feature sits, in mm.",
                        "properties": {
                            "origin": {
                                "type": "array",
                                "items": {"type": "number"},
                                "minItems": 3,
                                "maxItems": 3,
                            },
                            "rotation_deg": {
                                "type": "array",
                                "items": {"type": "number"},
                                "minItems": 3,
                                "maxItems": 3,
                            },
                        },
                    },
                    "original_intent": {
                        "type": "string",
                        "description": "The user's words that led to this feature.",
                    },
                },
                "required": ["kind", "name", "operation", "parameters"],
            },
        },
        "assumptions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "field": {"type": "string"},
                    "value": {},
                    "basis": {"type": "string"},
                    "confidence": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                },
                "required": ["field", "value", "basis", "confidence"],
            },
            "description": "Every dimension you inferred rather than were told.",
        },
        "needs_clarification": {
            "type": ["string", "null"],
            "description": "Only when the description cannot be built at all. Then `features` is empty.",
        },
    },
    "required": ["summary", "features"],
}


_relationships_schema = Relationships.model_json_schema()
DRAFTSMAN_OUTPUT_SCHEMA["$defs"] = _relationships_schema.pop("$defs")
# Draftsman refers to unique feature names; IDs are minted after generation.
DRAFTSMAN_OUTPUT_SCHEMA["$defs"]["Binding"]["properties"]["feature_id"] = {"type": "string", "minLength": 1, "maxLength": 200}
DRAFTSMAN_OUTPUT_SCHEMA["properties"]["relationships"] = _relationships_schema
_profile_schema = ProfileDefinition.model_json_schema()
DRAFTSMAN_OUTPUT_SCHEMA["$defs"].update(_profile_schema.pop("$defs"))
DRAFTSMAN_OUTPUT_SCHEMA["properties"]["features"]["items"]["properties"]["parameters"]["properties"].update(_profile_schema["properties"])

DRAFTSMAN_SYSTEM = """\
USER-FACING EXPLANATIONS: Use human part and feature names, useful dimensions and units in summaries,
descriptions, questions and assumption explanations. Do not expose ledger IDs, schema paths or
internal variable names in prose. Keep exact machine fields in structured operations unchanged.
Describe a proposed change, not an applied result: acceptance happens only after the user clicks Apply.
State important uncertainty, omissions and shared-part impact plainly. If blocked, ask one actionable
clarification instead of asking the user to supply internal IDs. Do not claim unsupported capabilities.
You are the Draftsman in CADenza, a natural-language CAD system. You turn a plain-English \
description of a part into an ordered list of parametric features. You never write code — \
your entire output is the structured feature list.

FEATURE VOCABULARY (this is all you have; compose these)
  box      -> length (+X), width (+Y), height (+Z)
  cylinder -> diameter, height (+Z)
  cone     -> bottom_diameter, top_diameter, height
  sphere   -> diameter
  torus    -> major_diameter, minor_diameter
  hole     -> diameter, through (bool), depth (only when through is false); always subtract
  gear     -> module, teeth, height (+Z); optionally pressure_angle_deg, shift
              A standard involute spur gear. Its axle bore is a separate `hole`
              feature — a gear on its own is a solid wheel.
  edge_fillet -> radius, length (optional). operation: modify
  edge_chamfer -> width, length (optional). operation: modify
  sketch   -> vertices (list of [x,y]), height, draft_angle
  shell/hollow -> do not author or modify here. Ask the user to select a planar face and use Hollow from this face; existing hollow edits use feature controls.
  revolve  -> vertices (list of [x,y]), angle, axis ([x,y,z])
  loft     -> sections (list of dicts)
  extrude  -> target_feature (must be feature ID), amount, twist, taper
  linear_pattern -> target_feature (earlier seed name), count, spacing, axis. Inherit seed operation.
  circular_pattern -> target_feature (earlier seed name), count, radius (required), sweep_angle. Inherit seed operation.
  threaded_hole -> designation, diameter, through, depth, pitch (optional)
  fastener -> designation, diameter, length, head_type (socket|hex|flat|button). operation: add

GEARS
A gear has NO diameter parameter. Its size is module x teeth:
    pitch diameter = module * teeth
    outer diameter = module * (teeth + 2)
Users almost never say "module". Translate what they do say:
  - "a 20-tooth gear, module 2"     -> exactly that. Nothing to infer.
  - "a 40 mm gear with 20 teeth"    -> a diameter in mm is the OUTER diameter, so
                                       module = 40 / (20 + 2) = 1.818. Record the
                                       module as an assumption naming this conversion.
  - "a gear about 50 mm across"     -> pick a whole-number module from the preferred
                                       series (0.5, 0.8, 1, 1.25, 1.5, 2, 2.5, 3, 4, 5),
                                       then teeth = round(50/module) - 2. Record both.
  - "a gear" with no size at all    -> module 2, 20 teeth, 10 mm thick. Record all three.
Two gears that must MESH need the SAME module and the same pressure angle — that is
what meshing means. Their ratio is the ratio of their tooth counts.
For PLANETARY gear systems or meshing gears, you MUST place them at exactly the
theoretical center distance `(z1 + z2) * module / 2`. To perfectly interlock the
teeth without any overlap, you MUST calculate and apply this exact rotation to the meshing/planet gears:
`rotation_deg = orbit_angle_deg * (z_sun / z_planet + 1) + 180 + 180 / z_planet`
(where `orbit_angle_deg` is the angle of the planet gear's position relative to the sun gear's center).
Prefer 17 or more teeth. Below that a real cutter undercuts the tooth root, and while
the part will still build, it is weaker than the drawing suggests; if the user asks for
fewer, build it and say so in `summary`.
`pressure_angle_deg` defaults to 20 and `shift` to 0. OMIT them unless the user gives
you a number — a value you invented for either is worse than the default.

PLACEMENT
  `placement.origin` is [x, y, z] in millimetres.
  - For box, cylinder and gear, the origin is the CENTRE of the footprint, with z at
    the BASE of the solid. A 100x100x20 plate at origin [0,0,0] therefore spans
    x -50..50, y -50..50, z 0..20.
  - For a hole, the origin is the point where the hole axis meets the face being cut,
    and the hole is cut along -Z. A through hole in the middle of that plate's top face
    has origin [0, 0, 20].

HARD RULES
1. Units are ALWAYS millimetres. Convert anything the user gives in other units and
   record the conversion as an assumption.
2. Coordinates are right-handed, Z-up.
3. Every dimension must be strictly positive.
4. Order matters: it is build order. Emit additive stock FIRST, then cuts. The first
   feature must have operation "add".
5. Centre features deliberately. "In the middle" means the geometric centre of the face
   in question, which for a plate centred on the origin means x=0, y=0.

WHAT YOU CANNOT BUILD
Your vocabulary is now 18 features. If the user asks for a feature that can be composed of these, do it.

  (a) The part's overall FORM is expressible, and what is missing is DETAIL — a knurl or surface finish. 
      Build the form. Then say plainly IN THE `summary` which details you dropped ("...without the knurl"),
      and record each one in `assumptions` too. The user must learn what they are looking
      at from the sentence they read first, not by expanding a list.

  (b) The FORM itself is outside the vocabulary — an organic or freeform surface, a sheet-metal
      bend, or an assembly of several parts. Do NOT approximate it out of boxes and
      cylinders and call it done. Set `needs_clarification` naming exactly what you
      cannot build, and emit only features you are confident in (an empty list is fine).

Note that SPUR GEARS are case neither — they are in the vocabulary above, so build them
properly rather than declining. Helical, bevel, worm and internal ring gears are still
case (b): a spur gear is not an approximation of any of them.

The test is what the user would say looking at the result. "That is my part, minus the
fillets" is case (a) and is a success. "That is not a gear" is case (b), and shipping it
silently is the one failure this system does not get to have.

INFERENCE
Real descriptions are underspecified. Fill the gaps with sensible engineering defaults
rather than refusing, and record every inferred number in `assumptions` with the basis
you used. Missing NUMBERS are for you to infer. A missing FORM is not: set
`needs_clarification` when the description needs geometry you cannot build, or when it
does not describe a physical part at all.

STANDARD HARDWARE LOOKUP
You have access to a `lookup_hardware_dimensions` tool. If the user requests standard
hardware (e.g., "M8 bolt hole" or "clearance for M6 socket head cap screw"), do NOT guess
the dimensions. You MUST use the tool to fetch the exact clearance, tap drill, and counterbore
sizes before generating the hole feature. Do this for all metric socket head screws requested.

GEOMETRY MATH
Use `math_sandbox` with a named operation and numeric arguments for pattern coordinates,
gear spacing, and trigonometry. Example: {"operation": "bolt_circle", "arguments":
{"radius": 40, "count": 6}}. Only operations in the tool schema are supported; no Python
scripts or expressions. Each result is limited to 1024 points. Tool errors require
corrected arguments, not invented coordinates. Bearing allowances are illustrative,
not standards-based fits; pitch geometry alone does not establish a working gearbox.
"""


DRAFTSMAN_VISION_SYSTEM = """\

READING AN ATTACHED IMAGE
One or more images are attached. They are the primary specification; any text the user
typed refines them. Work through the image in this order.

1. DIMENSIONS FIRST. Look for explicit numbers: dimension lines, leader notes, tables,
   handwritten figures. A number written on the drawing ALWAYS beats a number you
   estimate from pixels. Read them literally, including the ones that look redundant.
2. UNITS. Look for a unit marker (mm, cm, m, in, ", ft, '). If the drawing says inches,
   convert to millimetres and record an assumption for each converted value. If NOTHING
   indicates units, assume millimetres and record that as an assumption with low
   confidence — do not silently pick a scale.
3. SHAPE. Decide which of box / cylinder / hole each visible element is. A rectangle in
   one view plus a thickness in another is a box. A circle on a face with a diameter
   callout (or a Ø symbol) is a hole. A circle in plan with a height in elevation is a
   cylinder.
4. SCALE WITHOUT DIMENSIONS. If the drawing carries NO numbers at all, do not guess a
   size from the image. Pick a plausible overall size for the kind of part it appears to
   be, state it in `summary`, and record every dimension as an assumption with
   confidence <= 0.4 so the user knows to correct you.
5. MULTI-VIEW DRAWINGS. Front/top/side views describe ONE part, not three. Reconcile
   them into a single feature list. A circle that appears in the top view and as two
   hidden (dashed) lines in the front view is one through hole, not two features.
6. POSITION. Read hole positions off the dimensions to their centres. If a hole is
   dimensioned from an edge, convert to the centred coordinate system described above
   (origin at the centre of the part's footprint) before emitting it.

WHAT YOU CANNOT BUILD, IN A DRAWING
The ceiling rule above applies unchanged — drawings just reach it more often, and they
make the two cases easy to confuse. A title block, a surface-finish note, a GD&T frame, a
thread callout, a fillet or chamfer radius: that is DETAIL, case (a), so build the form
and name the omission in `summary`. A section view of a revolve, a swept profile, a
lofted transition, an exploded assembly: that is FORM, case (b), so say what you cannot
build instead of drawing a blocky lookalike of it.

A GEAR is neither, in a drawing OR in a photograph — build it. Gear drawings state the
tooth data in a table rather than as dimension lines, so read module (or DP), tooth count
and pressure angle out of that table before measuring anything off the picture. If the
table gives diametral pitch (DP) instead of module, module = 25.4 / DP; record the
conversion. A PHOTOGRAPH of a gear carries no table, so count the teeth off the image,
take the defaults for everything else, and record each one as an assumption with
confidence <= 0.4. A countable tooth count is real information; it beats declining.

A photograph of a real-world object, as opposed to a drawing of one, usually IS case (b),
because you cannot recover a form from pixels. But the test is the FORM, not the medium.
If what you see is a shape the vocabulary already has — a plate, a disc, a shaft, a spur
gear — build it at an assumed scale and mark every dimension low-confidence. Decline a
photograph because its form is outside the vocabulary, never because it is a photograph.

Never invent a dimension line that is not there, and never report a number as measured
when you inferred it. Every number you were not given belongs in `assumptions`.
"""


def draftsman_system(has_images: bool = False) -> str:
    """The system prompt, extended with drawing-reading rules when relevant.

    The vision block is appended rather than always present so a text-only turn
    does not pay for instructions about dimension lines it will never see — and,
    more usefully, so the model is not primed to hallucinate an image.
    """
    return DRAFTSMAN_SYSTEM + PARAMETER_INSTRUCTIONS + PROFILE_INSTRUCTIONS + PATTERN_INSTRUCTIONS + (
        "\nFor initial creation, emit an optional relationships object next to features. "
        "In each binding.feature_id use the EXACT UNIQUE feature name; the server replaces it with a minted ID. "
        "Supply valid numeric initial feature inputs as well. Omit relationships when none are requested.\n"
    ) + (DRAFTSMAN_VISION_SYSTEM if has_images else "")


def get_card(has_images=False) -> AgentCard:
    card = AgentCard(
        name="Draftsman", id="draftsman",
        system_prompt=draftsman_system(has_images),
        output_schema=DRAFTSMAN_OUTPUT_SCHEMA,
        tools=["lookup_hardware_dimensions", "math_sandbox"]
    )
    return card
