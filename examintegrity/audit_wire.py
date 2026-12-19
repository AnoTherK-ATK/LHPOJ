import base64
import hashlib
import json
import re
from datetime import datetime, timezone
from uuid import UUID

from cryptography.exceptions import InvalidSignature

FORMAT = 'lhpoj-audit-anchor-v1'
DOMAIN = b'LHPOJ independent audit anchor v1\x00'


class AuditIntegrityError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def canonical_bytes(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode('utf-8')


def digest(value):
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def valid_uuid(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except ValueError:
        return False


def valid_sha(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value) is not None


def now_text():
    return datetime.now(timezone.utc).isoformat()


def sign_message(private_key, body):
    signature = private_key.sign(DOMAIN + canonical_bytes(body))
    return {'body': body, 'signature': base64.b64encode(signature).decode('ascii')}


def verify_message(public_key, message):
    try:
        if set(message) != {'body', 'signature'} or not isinstance(message['body'], dict):
            raise ValueError
        signature = base64.b64decode(message['signature'], validate=True)
        public_key.verify(signature, DOMAIN + canonical_bytes(message['body']))
    except (InvalidSignature, TypeError, KeyError, ValueError) as error:
        raise AuditIntegrityError('ANCHOR_SIGNATURE_INVALID') from error
    return message['body']
