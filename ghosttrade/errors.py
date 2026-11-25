"""Public operational errors must contain only static, non-secret descriptions."""
class SafetyError(ValueError):
    pass


def public_error(exc):
    return str(exc) if isinstance(exc,SafetyError) else type(exc).__name__
