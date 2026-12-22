"""Independent STEP inspection and fresh-process project reopening; JSON stdout."""
import argparse
import asyncio
import json
from pathlib import Path
from typing import Any


def measure(path, points) -> dict[str, Any]:
    from build123d import GeomType, Vector, import_step
    def bounds(solid):
        box = solid.bounding_box()
        return dict(volume=solid.volume, minimum=list(box.min), maximum=list(box.max))
    shape = import_step(str(path))
    cylinders = []
    for face in shape.faces():
        if face.geom_type != GeomType.CYLINDER:
            continue
        axis = face.axis_of_rotation
        if axis is None:
            continue
        center, normal = face.center(), face.normal_at()
        displacement = center - axis.position
        radial = displacement - axis.direction * displacement.dot(axis.direction)
        box = face.bounding_box()
        cylinders.append(dict(radius=face.radius, axis=list(axis.direction), origin=list(axis.position),
            minimum=list(box.min), maximum=list(box.max), inward=normal.dot(radial) < 0))
    solids = list(shape.solids())
    return dict(**bounds(shape), valid=shape.is_valid, solids=len(solids),
        per_solid=[bounds(s) for s in solids], cylinders=cylinders,
        material=[any(s.is_inside(Vector(*p), tolerance=1e-6) for s in solids) for p in points])


async def reopen(database, project, target, output):
    from cadenza_backend.evaluation.design_evaluation import QuietLogger
    from cadenza_backend.geometry_gateway.geometry_jobs import build_design, runner
    from cadenza_backend.state.projects import ProjectRepository
    from cadenza_backend.state.session import Session, LedgerStore
    document, version = ProjectRepository(Path(database)).load(project)
    session = Session(primary_ledger_id=document.primary_ledger_id,
        stores={key: LedgerStore(ledger) for key, ledger in document.ledgers.items()})
    session.logger = QuietLogger()
    session.history, session.redo = document.history, document.redo
    try:
        outcome = await build_design(session.snapshot(), target)
        if not outcome.ok or outcome.stub or not outcome.step:
            raise AssertionError(f"Fresh backend build failed: {outcome.detail}")
        Path(output).write_bytes(outcome.step)
        return dict(document=document.model_dump(mode="json"), version=version)
    finally:
        runner.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", type=Path)
    parser.add_argument("--points", type=Path)
    parser.add_argument("--database")
    parser.add_argument("--project")
    parser.add_argument("--target")
    args = parser.parse_args()
    restored = None
    if args.database:
        if not args.project or not args.target:
            parser.error("Reopening requires project and target")
        restored = asyncio.run(reopen(args.database, args.project, args.target, args.step))
    points = json.loads(args.points.read_text(encoding="utf-8")) if args.points else []
    result = measure(args.step, points)
    if restored:
        result["restored"] = restored
    print(json.dumps(result, allow_nan=False))
