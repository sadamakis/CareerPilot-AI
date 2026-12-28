__version__ = "0.1.0"

from careerpilot.modes import enforce

# Before anything else is loaded, so nothing can connect earlier.
enforce()
