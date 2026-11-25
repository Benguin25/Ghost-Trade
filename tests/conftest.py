"""All automated tests are credential-free and cannot call the Alpaca network."""
import pytest


@pytest.fixture(autouse=True)
def offline_alpaca(monkeypatch):
    import requests
    monkeypatch.setenv('APCA_API_KEY_ID','offline-test-key')
    monkeypatch.setenv('APCA_API_SECRET_KEY','offline-test-secret')
    def blocked(*args,**kwargs):
        raise AssertionError('Network access is forbidden in offline tests')
    monkeypatch.setattr(requests.Session,'request',blocked)
