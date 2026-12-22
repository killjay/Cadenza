from dataclasses import dataclass, field
from cadenza_backend.agents.runtime.protocol import AgentInput, HANDOFFS, VERSION

@dataclass
class AgentCard:
    name: str
    system_prompt: str
    output_schema: dict
    tools: list[str] = field(default_factory=list)
    id: str = ""

    @property
    def agent_id(self) -> str:
        return self.id or self.name.lower().replace(" ", "_")

    @property
    def handoffs(self) -> frozenset[str]:
        return HANDOFFS.get(self.agent_id, frozenset())

    @property
    def protocol_version(self) -> int:
        return VERSION

    @property
    def input_contract(self) -> type[AgentInput]:
        return AgentInput
