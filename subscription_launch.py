"""Subscriptions stay paused until the owner explicitly requests a launch."""
# Deliberately not controlled by an environment variable or a timer.
SUBSCRIPTIONS_LIVE = False
UNAVAILABLE = 'Subscriptions and bot renting are currently unavailable.'

def available():
    return SUBSCRIPTIONS_LIVE

def require_available():
    if not available():
        raise ValueError(UNAVAILABLE)
