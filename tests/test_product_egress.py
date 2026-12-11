import importlib.util
from pathlib import Path
import socket
import pytest


def load_helper():
    spec = importlib.util.spec_from_file_location('egress', Path(__file__).parents[1] / 'tools/refresh_eduzz_egress_allowlist.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_smtp_dns_answers_join_eduzz_allowlist_without_static_addresses(monkeypatch):
    module = load_helper()
    module.HOSTS = module.PRODUCTION_HOSTS
    calls = []
    def resolve(host, port, *args):
        calls.append(host)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('8.8.8.8' if host == 'smtp.hostinger.com' else '1.1.1.1', port))]
    monkeypatch.setattr(module.socket, 'getaddrinfo', resolve)
    addresses = module.resolve_addresses()
    assert set(calls) == {'api.eduzz.com', 'accounts-api.eduzz.com', 'smtp.hostinger.com'}
    assert '8.8.8.8' in addresses
    assert '8.8.8.8' in module.render(addresses)
    monkeypatch.setattr(module.socket, 'getaddrinfo', lambda *args: [(2, 1, 6, '', ('127.0.0.1', 443))])
    with pytest.raises(RuntimeError):
        module.resolve_addresses()


def test_production_helper_targets_only_production_unit_when_selected(monkeypatch):
    module = load_helper()
    assert module.HOSTS == ('api.eduzz.com', 'accounts-api.eduzz.com')
    monkeypatch.setattr(module, 'resolve_addresses', lambda: ['8.8.8.8'])
    monkeypatch.setattr(Path, 'exists', lambda self: True)
    monkeypatch.setattr(Path, 'read_text', lambda *args, **kwargs: module.render(['8.8.8.8']))
    assert module.main(production=True) == 0
    assert module.UNIT == 'vivaion-conecta-product-prod-api.service'
    assert module.HEALTH_URL == 'http://127.0.0.1:8090/api/v1/healthz'
