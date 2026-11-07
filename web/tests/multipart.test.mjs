import test from "node:test";
import assert from "node:assert/strict";
import { loadModule } from "./load-module.mjs";

const plan = { target: { mode: "initialize", name: "Fixture" }, sources: [{ key: "source_plate", name: "Plate", steps: [
  { op: "create_step", local_id: "local_stock", feature: { op: "add_feature", kind: "box", name: "Stock", operation: "add",
    parameters: { length: 40, width: 20, height: 8 }, placement: { origin: [0, 0, 0], rotation_deg: [0, 0, 0] } } },
  { op: "create_step", local_id: "local_pattern", feature: { op: "add_linear_pattern", name: "Row", target_local_id: "local_stock", count: 2, spacing: 50, direction: "+x" } }
] }], instances: [{ key: "instance_plate", name: "Base", source: { kind: "new", key: "source_plate" }, placement: { origin: [0, 0, 0], rotation_deg: [0, 0, 0] } }] };

test("review fields identify sharing and coordinates; edits never mutate original or structural fields", async () => {
  const m = await loadModule("../src/lib/multipart.ts");
  const groups = m.planGroups(plan);
  assert.ok(groups[1].note.includes("source-local"));
  assert.ok(groups[2].note.includes("project"));
  const edits = { "sources.0.steps.0.feature.parameters.height": "9.5", "sources.0.name": "Renamed", "instances.0.placement.origin.0": "-20",
    "sources.0.key": "injected", "sources.0.steps.1.feature.direction": "-x" };
  const updated = m.revisePlan(plan, edits);
  assert.equal(updated.sources[0].steps[0].feature.parameters.height, 9.5);
  assert.equal(updated.instances[0].placement.origin[0], -20);
  assert.equal(updated.sources[0].name, "Renamed");
  assert.equal(updated.sources[0].key, "source_plate");
  assert.equal(updated.sources[0].steps[1].feature.direction, "+x");
  assert.equal(plan.sources[0].steps[0].feature.parameters.height, 8);
});

test("empty, nonfinite and fractional count inputs cannot be submitted for validation", async () => {
  const m = await loadModule("../src/lib/multipart.ts");
  for (const value of ["", " ", "NaN", "Infinity", "2.5", "1e999"])
    assert.throws(() => m.revisePlan(plan, { "sources.0.steps.1.feature.count": value }));
  assert.throws(() => m.revisePlan(plan, { "sources.0.name": "  " }));
});
