import io
import logging
import pytest


def test_app_info_warning_reach_stderr_without_private_data(monkeypatch):
    from app.logging_config import configure_product_logging
    stream = io.StringIO()
    monkeypatch.setattr('sys.stderr', stream)
    configure_product_logging()
    configure_product_logging()
    logging.getLogger('app.product_app').info('Vivaion OIDC callback rejected: %s', 'IDENTITY_AUTO_PROVISION_DISABLED')
    logging.getLogger('app.product_app').warning('Vivaion OIDC callback failed (%s)', 'RuntimeError')
    try:
        raise ValueError('synthetic@example.test 529.982.247-25 bearer-secret')
    except ValueError:
        logging.getLogger('app.future').warning('Payload %s', {'email': 'synthetic@example.test'}, exc_info=True)
    logging.getLogger('app.product_app').info('Vivaion OIDC callback rejected: %s', 'synthetic@example.test')
    logging.getLogger('app.future').info({'email': 'synthetic@example.test'})
    output = stream.getvalue()
    assert output.count('IDENTITY_AUTO_PROVISION_DISABLED') == 1
    assert 'INFO app.product_app' in output
    assert 'WARNING app.product_app' in output and 'RuntimeError' in output
    assert 'WARNING app.future' in output
    for private in ['synthetic@example.test', '529.982.247-25', 'bearer-secret', 'Traceback']:
        assert private not in output
