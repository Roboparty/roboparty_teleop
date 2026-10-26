"""Device adapters; each SDK has a single owner process."""

__all__ = ["PNAdapter", "JsonlProvider", "PNLinkProvider"]


def __getattr__(name):
    if name in __all__:
        from .pnlink import JsonlProvider, PNAdapter, PNLinkProvider
        return {"PNAdapter": PNAdapter, "JsonlProvider": JsonlProvider,
                "PNLinkProvider": PNLinkProvider}[name]
    raise AttributeError(name)
