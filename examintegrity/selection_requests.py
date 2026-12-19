import json
import re
from uuid import UUID

from django.core.exceptions import RequestDataTooBig

from examintegrity.confirmation_auth import ArchiveAuthError


def _unique_object(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError('Repeated JSON key')
    return data


def json_payload(request, *, required, optional=(), max_bytes=16384):
    try:
        if request.content_type != 'application/json' or int(request.META.get('CONTENT_LENGTH') or 0) > max_bytes:
            raise ValueError
        body = request.body
        if len(body) > max_bytes:
            raise ValueError
        data = json.loads(body, object_pairs_hook=_unique_object)
        json.dumps(data, ensure_ascii=False, allow_nan=False).encode('utf-8')
    except (RequestDataTooBig, UnicodeError, ValueError, RecursionError):
        raise ArchiveAuthError('INVALID_SELECTION') from None
    if not isinstance(data, dict) or not set(required) <= data.keys() <= set(required) | set(optional):
        raise ArchiveAuthError('INVALID_SELECTION')
    return data


def idempotency_key(request):
    key = request.headers.get('Idempotency-Key', '')
    if not re.fullmatch(r'[!-~]{16,128}', key):
        raise ArchiveAuthError('INVALID_SELECTION')
    return key


def selection_version(request):
    etag = request.headers.get('If-Match', '')
    if not re.fullmatch(r'"(?:0|[1-9][0-9]{0,9})"', etag):
        raise ArchiveAuthError('SELECTION_STALE')
    return int(etag[1:-1])


def is_submission_id(value):
    return isinstance(value, int) and not isinstance(value, bool) and 0 < value <= 2147483647


def request_uuid(value):
    try:
        if isinstance(value, str):
            return UUID(value)
    except ValueError:
        pass
    raise ArchiveAuthError('INVALID_SELECTION')
