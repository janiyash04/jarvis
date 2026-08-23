"""The authoritative JARVIS agent runtime.

Everything a model is allowed to *do* passes through this package. The design
rule that motivates it: JARVIS may only claim an action happened when an
execution record proves it happened. Prompts request that behavior; this
package enforces it in code.

Layout:

- ``ledger``       typed action states and the per-turn execution record
- ``gateway``      the single authorization/execution/verification path
- ``truthfulness`` deterministic reconciliation of model claims vs. evidence
- ``loop``         the explicit, bounded model/tool loop
- ``runtime``      the one request pipeline shared by voice and typed input
- ``retrieval``    grounded, cited, budgeted context assembly
"""

from .ledger import (
    ActionState,
    ExecutionLedger,
    ExecutionRecord,
    SideEffect,
    SuccessContract,
)

__all__ = [
    "ActionState",
    "ExecutionLedger",
    "ExecutionRecord",
    "SideEffect",
    "SuccessContract",
]
