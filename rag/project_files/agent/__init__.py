"""FactoryPulse V0.5 agent package.

The package contains:

* ``tools``   - seven read-only SQL/data functions registered as LangChain tools
* ``logger``  - persistent SQLite action logging (``agent_action_logs``)
* ``prompts`` - grounded answer prompts and deterministic answer formatting
* ``graph``   - the LangGraph workflow that plans, executes and answers
* ``task_suite`` - the five evidence-based V0.5 test tasks
"""
from agent.graph import FactoryPulseAgent, run_agent
from agent.logger import ActionLogger
from agent.tools import TOOLS, TOOL_MAP

__all__ = [
    "ActionLogger",
    "FactoryPulseAgent",
    "TOOLS",
    "TOOL_MAP",
    "run_agent",
]
