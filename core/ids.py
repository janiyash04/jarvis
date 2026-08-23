"""Opaque identifiers shared across requests, sessions, plans, and tasks."""

from uuid import uuid4


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex}"


def new_request_id() -> str:
    return _new_id("req")


def new_session_id() -> str:
    return _new_id("session")


def new_plan_id() -> str:
    return _new_id("plan")


def new_task_id() -> str:
    return _new_id("task")

