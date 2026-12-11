"""Send bounded application events to stderr for systemd's journal."""
import copy
import logging
import re
import sys

SAFE_MESSAGES = {
    'Vivaion OIDC callback rejected: %s',
    'Vivaion OIDC callback failed (%s)',
    'Vivaion identity CPF matcher failed (%s)',
    'Vivaion back-channel logout persistence failed (%s)',
}


class ApplicationEventFormatter(logging.Formatter):
    """Only approved event templates and code/type identifiers enter the journal."""
    def format(self, record):
        safe = copy.copy(record)
        safe.exc_info = safe.exc_text = safe.stack_info = None
        if not re.fullmatch(r'app(?:\.[A-Za-z_][A-Za-z_0-9]*)*', safe.name):
            safe.name = 'app'
        if isinstance(safe.msg, str) and safe.msg in SAFE_MESSAGES and isinstance(safe.args, tuple) and len(safe.args) == 1:
            value = safe.args[0]
            safe.args = (value if isinstance(value, str) and re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]{0,95}', value) else '[redacted]',)
        else:
            safe.msg, safe.args = '[unstructured application event omitted]', ()
        return super().format(safe)


def configure_product_logging():
    logger = logging.getLogger('app')
    logger.setLevel(logging.INFO)
    logger.propagate = False
    handler = next((item for item in logger.handlers if getattr(item, '_product_journal_handler', False)), None)
    if handler is None:
        handler = logging.StreamHandler()
        handler._product_journal_handler = True
        logger.addHandler(handler)
    handler.stream = sys.stderr
    handler.setFormatter(ApplicationEventFormatter('%(levelname)s %(name)s %(message)s'))
