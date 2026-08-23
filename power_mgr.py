"""
Power state manager -- 2026-07-11 (blueprint Block 32).

Lock, sleep, shut down, or restart the PC by voice/command. Lock and sleep are
non-destructive (no unsaved work is lost by locking; sleep preserves state), so
they run immediately. Shutdown and restart CAN lose unsaved work, so they go
through the same voice.confirm() gate every other critical action uses, and are
issued with a short delay so a mistaken trigger can still be aborted
("shutdown /a").

No new dependencies: LockWorkStation/SetSuspendState via ctypes, shutdown via
the built-in `shutdown` command.
"""

import ctypes
import subprocess

import voice


def lock_pc() -> str:
    """Locks the PC (like pressing Win+L). Non-destructive. Call when the user
    asks to lock the computer/screen.
    """
    from desktop.runtime import get_desktop_manager

    return get_desktop_manager().power.execute("lock").message


def sleep_pc() -> str:
    """Puts the PC to sleep (suspend to RAM). Non-destructive -- open work is
    preserved. Call when the user asks to sleep/suspend the computer.
    """
    from desktop.runtime import get_desktop_manager

    return get_desktop_manager().power.execute("sleep").message


def shutdown_pc() -> str:
    """Shuts the PC down. This can lose unsaved work, so it always confirms
    first and then gives a few seconds' grace before powering off. Call when
    the user asks to shut down/power off the computer.
    """
    if not voice.confirm("shut down the PC"):
        return "Shutdown cancelled."
    from desktop.runtime import get_desktop_manager
    from security.runtime import confirmation_manager

    arguments = {"action": "shutdown"}
    token = confirmation_manager.issue(action="power.execute", target="shutdown", arguments=arguments)
    return get_desktop_manager().power.execute("shutdown", confirmation_token=token).message


def restart_pc() -> str:
    """Restarts the PC. Can lose unsaved work, so it confirms first and gives a
    few seconds' grace. Call when the user asks to restart/reboot the computer.
    """
    if not voice.confirm("restart the PC"):
        return "Restart cancelled."
    from desktop.runtime import get_desktop_manager
    from security.runtime import confirmation_manager

    arguments = {"action": "restart"}
    token = confirmation_manager.issue(action="power.execute", target="restart", arguments=arguments)
    return get_desktop_manager().power.execute("restart", confirmation_token=token).message


def cancel_shutdown() -> str:
    """Aborts a pending shutdown or restart that hasn't happened yet. Call if
    the user changes their mind after asking to shut down or restart.
    """
    from desktop.runtime import get_desktop_manager

    return get_desktop_manager().power.execute("cancel").message
