"""Bounded transport; never retry a broker POST inside the HTTP stack."""
from requests.adapters import HTTPAdapter


class TimeoutAdapter(HTTPAdapter):
    def __init__(self):
        super().__init__(max_retries=0)

    def send(self, request, **kwargs):
        if kwargs.get('timeout') is None:
            kwargs['timeout']=(5,15)
        return super().send(request,**kwargs)


def configure_transport(client):
    # Alpaca-py's RESTClient has no public timeout setting. Keep this small SDK
    # integration covered by contract tests when upgrading alpaca-py.
    if hasattr(client,'_session'):
        client._session.mount('https://',TimeoutAdapter())
        client._retry=0
    return client
