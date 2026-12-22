"""Native edge discovery and route guards; acceptance remains in design commands."""
from cadenza_backend.design.edit_preview import pending
from cadenza_backend.geometry_gateway.geometry_jobs import inspect
from cadenza_contracts.edge_modifiers import EdgeCandidatesResponse
from cadenza_contracts.errors import CadenzaError, ErrorCode
from cadenza_contracts.ledger import Feature, Ledger


def verify_general_modifier_preservation(before: dict[str, Ledger], after: dict[str, Ledger]) -> None:
    """General AI may rebuild existing modifiers, but cannot author their definitions."""
    def definitions(ledgers: dict[str, Ledger]):
        result = {}
        for lid, ledger in ledgers.items():
            owners: list[tuple[str | None, list[Feature]]] = [(None, ledger.features)]
            if ledger.assembly is not None:
                owners.extend((part.id, part.features) for part in ledger.assembly.parts)
            for owner, features in owners:
                for feature in features:
                    if feature.kind in ("fillet", "chamfer", "hollow", "hollow_floor_hole", "hollow_floor_boss", "hollow_post_bore", "shell") or (feature.kind == "revolve" and feature.parameters.corner_ids is not None):
                        result[(lid, owner, feature.id)] = feature.model_dump(mode="json")
        return result

    if definitions(before) != definitions(after):
        raise CadenzaError(ErrorCode.AGENT_INVALID_OUTPUT,
            "To round or chamfer an edge, select it in Properties > Round or chamfer an edge. "
            "For hollowing, select a planar face and choose Hollow from this face. "
            "To change an existing modifier or prepared revolve, use its feature controls or Edit with AI.")


async def candidates(session, request, emit):
    if request.base_revision != session.revision:
        raise CadenzaError(ErrorCode.REVISION_CONFLICT, "The part changed. Select its edges again.")
    if session.draft or pending(session):
        raise CadenzaError(ErrorCode.BUSY, "Finish the current draft or preview first.")
    source = session.stores.get(request.ledger_id)
    if source is None or source.ledger.assembly is not None:
        raise CadenzaError(ErrorCode.PATCH_UNKNOWN_TARGET, "Select a source part first.")
    base = session.snapshot()
    result = await inspect(source.ledger, {"query_type": "edge_candidates", "reference_version": request.reference_version}, base)
    if result.get("error"):
        raise CadenzaError(ErrorCode.GEOMETRY_INVALID_PARAMETER, result["error"])
    if session.snapshot() != base or session.revision != request.base_revision:
        raise CadenzaError(ErrorCode.REVISION_CONFLICT, "The part changed while loading its edges.")
    response = EdgeCandidatesResponse(**request.model_dump(), session_id=session.id, candidates=result["candidates"])
    if len(response.model_dump_json().encode("utf-8")) > 2*1024*1024:
        raise CadenzaError(ErrorCode.BAD_MESSAGE, "This part exceeds the edge display budget.")
    await emit(response)
