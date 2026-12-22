"""Static single-cylinder layout composed from existing part recipes."""
from cadenza_contracts.multipart_commands import MultipartPlan

DEFAULT_PISTON_DIAMETER = 40
DEFAULT_STROKE = 24
DIAMETRAL_CLEARANCE = 0.4


def _placement(origin, rotation=None):
    return dict(origin=origin, rotation_deg=rotation or [0, 0, 0])


def _primitive(key, name, kind, origin, *, operation="add", rotation=None, **parameters):
    return dict(op="create_step", local_id=f"local_{key}", feature=dict(
        op="add_feature", name=name, kind=kind, operation=operation,
        placement=_placement(origin, rotation), parameters=parameters))


def _part(key, name, origin, *steps):
    return (
        dict(key=f"source_{key}", name=name, steps=list(steps)),
        dict(key=f"instance_{key}", name=name, source=dict(kind="new", key=f"source_{key}"),
             placement=_placement(origin)),
    )


def engine_plan(piston: float, stroke: float) -> MultipartPlan:
    if not 28 <= piston <= 65 or not 12 <= stroke <= 42:
        raise ValueError("For this demonstrator, use a piston diameter of 28–65 mm and a stroke of 12–42 mm.")

    crank_radius = stroke / 2
    crank_height = crank_radius + 20
    crankpin_height = crank_height + crank_radius
    housing_bottom = crankpin_height + 10
    housing_size = piston + 20
    piston_bottom = housing_bottom + 10
    piston_height = piston * 0.55
    wrist_offset = 7
    rod_bottom = crankpin_height - 6
    wrist_to_rod_bottom = piston_bottom + wrist_offset - rod_bottom
    rod_height = wrist_to_rod_bottom + 6
    flywheel_y = -housing_size / 2 - 11
    along_y = [-90, 0, 0]
    spindle_diameter, crankpin_diameter, wrist_diameter = 10, 8, 6

    housing = _part("housing", "Cylinder Housing", [0, 0, housing_bottom],
        _primitive("body", "Housing stock", "box", [0, 0, 0], length=housing_size, width=housing_size, height=piston),
        _primitive("bore", "Cylinder bore", "hole", [0, 0, piston], operation="subtract",
                   diameter=piston + DIAMETRAL_CLEARANCE, through=True))
    piston_part = _part("piston", "Piston", [0, 0, piston_bottom],
        _primitive("body", "Piston stock", "cylinder", [0, 0, 0], diameter=piston, height=piston_height),
        _primitive("recess", "Rod clearance", "box", [0, 0, -1], operation="subtract",
                   length=17, width=8, height=wrist_offset + 8),
        # The recess splits the cross-drilling into two cylindrical surfaces.
        _primitive("wrist", "Wrist pin cross-drilling", "cylinder", [0, -piston / 2 - 1, wrist_offset],
                   operation="subtract", rotation=along_y, diameter=wrist_diameter + DIAMETRAL_CLEARANCE,
                   height=piston + 2))
    rod = _part("rod", "Connecting Rod", [0, 0, rod_bottom],
        _primitive("body", "Rod stock", "box", [0, 0, 0], length=14, width=6, height=rod_height),
        _primitive("crank", "Crankpin bore", "hole", [0, 3, 6], operation="subtract",
                   rotation=along_y, diameter=crankpin_diameter + DIAMETRAL_CLEARANCE, through=True),
        _primitive("wrist", "Wrist pin bore", "hole", [0, 3, wrist_to_rod_bottom], operation="subtract",
                   rotation=along_y, diameter=wrist_diameter + DIAMETRAL_CLEARANCE, through=True))
    crankshaft = _part("crankshaft", "Crankshaft", [0, 0, crank_height],
        _primitive("spindle", "Main spindle", "cylinder", [0, flywheel_y - 2, 0], rotation=along_y,
                   diameter=spindle_diameter, height=-8 - flywheel_y),
        _primitive("web", "Crank web", "cylinder", [0, -10.5, 0], rotation=along_y,
                   diameter=2 * (crank_radius + 5), height=5.5),
        _primitive("pin", "Offset crankpin", "cylinder", [0, -5.5, crank_radius], rotation=along_y,
                   diameter=crankpin_diameter, height=10.5))
    pin = _part("wrist_pin", "Wrist Pin", [0, -piston / 2 + 1, piston_bottom + wrist_offset],
        _primitive("body", "Pin stock", "cylinder", [0, 0, 0], rotation=along_y,
                   diameter=wrist_diameter, height=piston - 2))
    inner, outer = (spindle_diameter + DIAMETRAL_CLEARANCE) / 2, crank_radius + 12
    flywheel = _part("flywheel", "Flywheel", [0, flywheel_y, crank_height],
        dict(op="create_step", local_id="local_wheel", feature=dict(op="add_revolve", name="Flywheel rim",
            operation="add", placement=_placement([0, 0, 0]), angle=360,
            vertices=[[inner, 0], [outer, 0], [outer, 6], [inner, 6]])))

    sources, instances = zip(housing, piston_part, rod, crankshaft, pin, flywheel)
    return MultipartPlan.model_validate(dict(target=dict(mode="initialize", name="Single-cylinder Demonstrator"),
        sources=list(sources), instances=list(instances)))
