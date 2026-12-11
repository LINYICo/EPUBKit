def require_assertions() -> None:
    if not __debug__:
        raise RuntimeError("Acceptance checks require Python without optimization")
