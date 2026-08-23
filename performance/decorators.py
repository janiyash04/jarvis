"""Low-overhead decorators for runtime measurement points."""

from functools import wraps

def tracked(metric, *, operation: str):
    def decorate(function):
        @wraps(function)
        def wrapper(*args, **kwargs):
            from .runtime import performance_tracker

            with performance_tracker.timer(metric, tags={"operation": operation}):
                return function(*args, **kwargs)
        return wrapper
    return decorate
