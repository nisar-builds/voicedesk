"""The conversation: the prompt, the tool schemas, the gateway and the loop.

    app/conversation/prompt.py   what the assistant is told, built from the DB
    app/conversation/schema.py   the tools as the model sees them
    app/conversation/gateway.py  the single enforcement layer
    app/conversation/loop.py     one caller turn in, one spoken reply out

Nothing here enforces a booking rule. The rules are in `app.tools.booking`, and
the gateway is what guarantees the model reaches them only by proposing and
then confirming.
"""

from app.conversation.gateway import Gateway, GatewayDecision
from app.conversation.loop import ConversationLoop, TurnOutcome, start_conversation
from app.conversation.prompt import build_system_prompt, turn_state_note
from app.conversation.schema import CONFIRM_GATED, READ_TOOLS, WRITE_TOOLS, tool_specs

__all__ = [
    "CONFIRM_GATED",
    "ConversationLoop",
    "Gateway",
    "GatewayDecision",
    "READ_TOOLS",
    "TurnOutcome",
    "WRITE_TOOLS",
    "build_system_prompt",
    "start_conversation",
    "tool_specs",
    "turn_state_note",
]
