"""AgentOS: an operating-system layer for AI agents.

    from agentos import Kernel
    async with Kernel() as k:
        proc = await k.run("Research X and write a summary to notes/x.md")
        print(proc["result"])
"""
from .config import Config
from .kernel import DONE, FAILED, KILLED, PENDING, RUNNING, WAITING, Kernel, KernelError
from .profiles import Profile
from .tools import APPROVAL, SAFE, Tool, ToolContext, ToolRegistry

__version__ = "1.0.0"
__all__ = [
    "Kernel", "KernelError", "Config", "Profile", "Tool", "ToolContext", "ToolRegistry", "SAFE", "APPROVAL",
    "PENDING", "RUNNING", "WAITING", "DONE", "FAILED", "KILLED",
]
