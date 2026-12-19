import json
import re
from hashlib import sha256
from uuid import UUID

FIELD_NAME = 'LHPOJArchiveSeal'
PYHANKO_VERSION = '0.38.2'
MAX_UNSIGNED_BYTES = 4 * 1024 * 1024
MAX_SIGNED_BYTES = 5 * 1024 * 1024
TEST_REALM = 'TEST'
SYSTEM_MANAGED = 'SYSTEM_MANAGED'
ORGANIZER_MANAGED = 'ORGANIZER_MANAGED'
SIGN_TIMEOUT = 20


class SigningError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def fingerprint(blob):
    return sha256(blob).hexdigest()


def is_digest(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value) is not None


def valid_ref(value):
    return isinstance(value, str) and re.fullmatch('[A-Za-z0-9][A-Za-z0-9_-]{0,63}', value) is not None


def owner_scope(mode, contest_id):
    if mode == SYSTEM_MANAGED:
        return 'SYSTEM'
    if mode == ORGANIZER_MANAGED:
        return f'CONTEST:{contest_id}'
    raise SigningError('PROFILE_SCOPE')


def policy_digest(policy):
    return fingerprint(json.dumps(policy, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8'))


def validate_policy(policy, version=None):
    if (not isinstance(policy, dict) or
            set(policy) != {'version', 'realm', 'roots_der', 'require_timestamp', 'require_revocation'} or
            policy['realm'] != TEST_REALM or not isinstance(policy['version'], str) or
            not policy['version'].startswith('test-') or len(policy['version']) > 64 or
            (version is not None and policy['version'] != version) or
            type(policy['require_timestamp']) is not bool or type(policy['require_revocation']) is not bool or
            not isinstance(policy['roots_der'], list) or not 1 <= len(policy['roots_der']) <= 8 or
            any(not isinstance(root, str) or not 1 <= len(root) <= 8192 for root in policy['roots_der'])):
        raise SigningError('TRUST_POLICY_UNAVAILABLE')
    if policy['require_timestamp']:
        raise SigningError('TIMESTAMP_REQUIRED')
    if policy['require_revocation']:
        raise SigningError('REVOCATION_REQUIRED')
    return policy_digest(policy)


def signing_envelope(request, unsigned):
    fields = {'operation', 'render_attempt', 'unsigned_sha256', 'cert_fingerprint', 'policy_sha256',
              'mode', 'owner_scope', 'key_ref', 'contest_id', 'profile_version', 'realm'}
    if set(request) != fields:
        raise SigningError('INVALID_REQUEST')
    for field in ('operation', 'render_attempt'):
        value = request[field]
        try:
            if not isinstance(value, str) or str(UUID(value)) != value:
                raise ValueError
        except ValueError as error:
            raise SigningError('INVALID_REQUEST') from error
    for field in ('unsigned_sha256', 'cert_fingerprint', 'policy_sha256'):
        if not is_digest(request[field]):
            raise SigningError('INVALID_REQUEST')
    if (type(request['contest_id']) is not int or request['contest_id'] < 1 or
            type(request['profile_version']) is not int or request['profile_version'] < 1 or
            request['realm'] != TEST_REALM or not valid_ref(request['key_ref']) or
            request['owner_scope'] != owner_scope(request['mode'], request['contest_id'])):
        raise SigningError('INVALID_REQUEST')
    if (not unsigned.startswith(b'%PDF-') or len(unsigned) > MAX_UNSIGNED_BYTES or
            fingerprint(unsigned) != request['unsigned_sha256']):
        raise SigningError('UNSIGNED_MISMATCH')
