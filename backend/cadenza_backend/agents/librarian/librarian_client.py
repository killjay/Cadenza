"""Librarian request preparation and dispatch."""
from typing import Any
from cadenza_backend.agents.runtime.model_client import ModelClient
from cadenza_backend.agents.runtime.protocol import dispatch_agent
from cadenza_backend.parts.catalog import query_catalog
from cadenza_backend.agents.librarian.librarian_card import LibrarianOutput, get_card


async def run_librarian(prompt: str, client: ModelClient,
                        *, images: list[tuple[str, bytes]] | None = None) -> tuple[str, list[dict[str, Any]]]:
    """
    Analyzes a prompt to extract catalog queries, executes them, and returns the results.
    """
    
    # Use the model client to parse user intent into structured queries
    card = get_card()
    
    result = await dispatch_agent(client, validate=LibrarianOutput.model_validate,
        stage="librarian",
        agent_card=card,
        user=prompt,
        images=images,
    )
    
    result = result.payload
    
    all_results = []
    for q in result.queries:
        criteria = {}
        if q.category: criteria["category"] = q.category
        if q.type: criteria["type"] = q.type
        criteria.update(q.parameters)
        
        matches = query_catalog(criteria)
        all_results.append({
            "query": q.model_dump(),
            "matches": matches
        })
        
    return result.summary, all_results
