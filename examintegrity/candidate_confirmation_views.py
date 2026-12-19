import re

from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST

from examintegrity.assisted_confirmation import assisted_request, confirm_assisted
from examintegrity.candidate_confirmation import confirm_candidate
from examintegrity.candidate_review import candidate_bundle
from examintegrity.confirmation_auth import ArchiveAuthError, require_confirmation_session
from examintegrity.selection_requests import idempotency_key, json_payload, request_uuid
from examintegrity.signature_ink import validate_signature_strokes


@never_cache
@require_POST
@csrf_protect
def confirm_bundle(request, contest_key, bundle_id):
    try:
        require_confirmation_session(request)
        key = idempotency_key(request)
        payload = json_payload(
            request, max_bytes=768 * 1024,
            required=('challenge_token', 'selection_digest', 'consent_accepted', 'confirmation_method'),
            optional=('signature_strokes', 'assisted_request_id'),
        )
        digest = payload['selection_digest']
        if (payload['consent_accepted'] is not True or not isinstance(digest, str) or
                not re.fullmatch('[0-9a-f]{64}', digest)):
            raise ArchiveAuthError('INVALID_SELECTION')
        if payload['confirmation_method'] == 'CANDIDATE' and payload.get('assisted_request_id') is None:
            config, bundle = candidate_bundle(request, contest_key, bundle_id)
            try:
                strokes = validate_signature_strokes(payload.get('signature_strokes'))
            except ValueError:
                raise ArchiveAuthError('INVALID_SELECTION') from None
            receipt = confirm_candidate(request, config, bundle, key=key, payload=payload, normalized_strokes=strokes)
        elif payload['confirmation_method'] == 'ASSISTED' and 'signature_strokes' not in payload:
            config, assistance = assisted_request(contest_key, request_uuid(payload.get('assisted_request_id')))
            if assistance.bundle_id != bundle_id:
                raise ArchiveAuthError('CONFIRMATION_CHALLENGE_INVALID')
            receipt = confirm_assisted(request, config, assistance, key=key, payload=payload)
        else:
            raise ArchiveAuthError('INVALID_SELECTION')
    except ArchiveAuthError as error:
        return error.as_response()
    return JsonResponse(receipt, status=202)
