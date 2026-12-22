"""Assembler request preparation and dispatch."""
from typing import Any
from cadenza_backend.agents.runtime.model_client import ModelClient
from cadenza_backend.agents.runtime.protocol import dispatch_agent
from cadenza_backend.agents.assembler.assembler_card import AssemblerOutput, get_card


async def run_assembler(prompt: str, parts_context: str, client: ModelClient,
                        *, images: list[tuple[str, bytes]] | None = None) -> AssemblerOutput:
    
    card = get_card(images)
    
    result = await dispatch_agent(client, validate=AssemblerOutput.model_validate,
        stage="assembler",
        agent_card=card,
        user=f"Instructions: {prompt}\n\nAvailable Parts:\n{parts_context}",
        images=images,
    )
    
    return result.payload
