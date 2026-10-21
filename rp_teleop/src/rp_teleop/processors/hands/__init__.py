"""Hand retargeting processors used by the live hand workers."""

__all__ = ["RPHandRetargeter"]


def __getattr__(name):
    if name == "RPHandRetargeter":
        from .dexpilot import RPHandRetargeter
        return RPHandRetargeter
    raise AttributeError(name)
