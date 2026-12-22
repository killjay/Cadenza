import json
from cadenza_geometry.plan import BuildPlan, RFeature
from cadenza_geometry.builder import build_solid
from cadenza_geometry.contracts import GeometryError

def test_pattern_and_sketch():
    plan = BuildPlan(
        project_id="p1",
        name="test_part",
        revision=1,
        units="mm",
        features=[
            # Base sketch
            RFeature(
                id="feat_sketch_1",
                kind="sketch",
                operation="add",
                name="Base Polygon",
                origin=(0.0, 0.0, 0.0),
                rotation_deg=(0.0, 0.0, 0.0),
                p={"height": 10.0, "vertices": [[-50, -50], [50, -50], [0, 50]]}
            ),
            # Cut hole
            RFeature(
                id="feat_hole_1",
                kind="hole",
                operation="subtract",
                name="Center Hole",
                origin=(-20.0, -20.0, 10.0), # On top face
                rotation_deg=(0.0, 0.0, 0.0),
                through=True,
                depth=0.0,
                p={"diameter": 5.0}
            ),
            # Linear Pattern of hole
            RFeature(
                id="feat_pattern_1",
                kind="linear_pattern",
                operation="subtract",
                name="Hole Pattern",
                origin=(0.0, 0.0, 0.0),
                rotation_deg=(0.0, 0.0, 0.0),
                p={"target_feature": "feat_hole_1", "count": 3, "spacing": 15.0, "axis": (1.0, 0.0, 0.0)}
            )
        ]
    )
    
    try:
        solid = build_solid(plan)
        print("Final solid type:", type(solid))
        print("Solid valid?", solid.is_valid)
        print("Solid built successfully. Volume:", solid.volume)
        print("Num solids:", len(solid.solids()))
        print("Num faces:", len(solid.faces()))
        
        from build123d import export_step
        export_step(solid, "test_patterns.step")
        print("Exported to test_patterns.step")
    except GeometryError as e:
        print(f"Geometry error: {e.message} (Feature: {e.feature_id})")
        print("Detail:", e.detail)

if __name__ == "__main__":
    test_pattern_and_sketch()
