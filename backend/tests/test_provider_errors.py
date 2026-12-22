"""Provider failures preserve state and their classification across prompt routes."""
import asyncio
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock

import pytest

from cadenza_backend.orchestration import orchestrator
from cadenza_backend.design import design_prompts
from cadenza_backend.parts import part_commands
from cadenza_backend.assembly import assembly_prompts
from cadenza_backend.sketch import sketch_prompts
from cadenza_backend.agents.runtime.model_client import AIError, AIProviderError, ModelClient
from cadenza_backend.state.session import Session
from cadenza_contracts.errors import CadenzaError, ErrorCode
from cadenza_contracts.messages import PartPrompt
from .test_3d_intents import session_for, request as feature_request
from .test_assembly_prompts import established, request as assembly_request
from .test_sketch_prompts import seed, prompt_request


@pytest.mark.parametrize("provider", ["anthropic", "deepseek"])
@pytest.mark.parametrize("vocabulary", ["recipe", "multipart"])
def test_recipe_schema_reaches_provider_and_roundtrips_without_network(monkeypatch, provider, vocabulary):
    import json
    import httpx
    from copy import deepcopy
    from .test_model_client_usage import client, install_http
    from .test_part_recipes import flange
    from cadenza_backend.agents.runtime.design_intents import RECIPE_CARD, RECIPE_INTENT
    result = dict(kind="proposal", description="Create flange", operations=flange(), assumptions=[])
    card, adapter = RECIPE_CARD, RECIPE_INTENT
    if vocabulary == "multipart":
        from cadenza_backend.agents.multipart_planner.multipart_planner_client import CARD, INTENT
        from .test_multipart_plans import proposal
        result = proposal(Session())
        card, adapter = CARD, INTENT
    original = deepcopy(card.output_schema)
    calls = []
    if provider == "anthropic":
        import anthropic
        async def create(**kwargs):
            schema = kwargs["tools"][0]["input_schema"]
            assert schema["type"] == "object" and not any(k in schema for k in ("oneOf", "anyOf", "allOf"))
            assert "PartCreationStep" in schema["$defs"]
            calls.append(kwargs)
            return SimpleNamespace(content=[SimpleNamespace(type="tool_use", name="emit", input={"result": result})],
                stop_reason="tool_use", usage=None)
        monkeypatch.setattr(anthropic, "AsyncAnthropic", lambda **kw: SimpleNamespace(messages=SimpleNamespace(create=create), close=AsyncMock()))
    else:
        def respond(request):
            data = json.loads(request.content)
            assert data["response_format"] == {"type": "json_object"}
            assert "PartCreationStep" in json.dumps(data["messages"][1]["content"])
            calls.append(data)
            return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(result)}}]})
        install_http(monkeypatch, respond)
    raw = asyncio.run(client(provider).complete_json(stage="machinist", agent_card=card, user="Offline recipe"))
    parsed = adapter.validate_python(raw)
    assert parsed.kind == "proposal"
    assert len(calls) == 1 and card.output_schema == original


@pytest.mark.parametrize("route,failure", [(route, failure)
    for route in ("general", "feature", "part", "assembly", "sketch")
    for failure in ("unavailable", "timeout", "invalid", "deadline")
    if (route, failure) != ("general", "deadline")])
def test_prompt_failure_classification_and_unchanged_state(monkeypatch, plate_ledger, route, failure):
    code = {"unavailable": ErrorCode.AGENT_UNAVAILABLE, "timeout": ErrorCode.AGENT_TIMEOUT,
        "invalid": ErrorCode.AGENT_INVALID_OUTPUT, "deadline": ErrorCode.AGENT_TIMEOUT}[failure]
    error = (AIError("invalid fixture output") if failure == "invalid" else
             asyncio.TimeoutError() if failure == "deadline" else AIProviderError("Safe provider failure", code))
    provider = SimpleNamespace(complete_json=AsyncMock(side_effect=error))
    events = []
    async def emit(message): events.append(message)
    session = Session()
    component_id = ""
    if route == "feature": session = session_for(plate_ledger)
    if route == "assembly":
        session, (component, _) = established()
        component_id = component.id
    if route == "sketch":
        session = seed()
        monkeypatch.setattr(ModelClient, "complete_json", provider.complete_json)
    before = session.snapshot()
    revision, history = session.revision, list(session.history)
    draft_before = session.draft.state.model_copy(deep=True) if session.draft else None

    async def run():
        if route == "general":
            await orchestrator.handle_prompt(session, "failure", "Create a plate", [], emit, client=cast(ModelClient, provider))
        elif route == "feature":
            await design_prompts.handle_design_prompt(session, feature_request(session), emit, client=provider)
        elif route == "part":
            await part_commands.prompt_part(session, PartPrompt(message_id="failure", base_revision=session.revision,
                name="New part", prompt="Create a plate"), emit, client=provider)
        elif route == "assembly":
            await assembly_prompts.handle_assembly_prompt(session, assembly_request(session, component_id), emit, client=provider)
        else:
            await sketch_prompts.handle_sketch_prompt(session, prompt_request(session), emit)

    if route == "general":
        asyncio.run(run())
        errors = [e for e in events if e.type == "error"]
        assert len(errors) == 1 and errors[0].code == code
    else:
        with pytest.raises(CadenzaError) as caught: asyncio.run(run())
        assert caught.value.code == code
    provider.complete_json.assert_awaited_once()
    assert session.snapshot() == before and session.revision == revision and session.history == history
    assert session.preview is None
    if session.draft:
        assert session.draft.state == draft_before and session.draft.proposal is None
