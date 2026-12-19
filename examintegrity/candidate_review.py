import hashlib

from examintegrity.bundle_manifest import CANONICAL_VERSION
from examintegrity.confirmation_auth import ArchiveAuthError, require_confirmation_session
from examintegrity.models import ExamSelectionBundle
from examintegrity.policy import ArchiveAction, can_access
from examintegrity.selection_audit import digest_json


def candidate_bundle(request, contest_key, bundle_id):
    require_confirmation_session(request)
    bundle = ExamSelectionBundle.objects.select_related(
        'contest__exam_settings', 'enrollment__room', 'enrollment__participation', 'enrollment__profile',
    ).filter(
        pk=bundle_id, contest__key=contest_key, contest__exam_settings__enabled=True,
        enrollment__profile__user=request.user, canonicalizer_version=CANONICAL_VERSION,
    ).first()
    if bundle is None or not can_access(
        request.user, ArchiveAction.OWN_REVIEW, contest=bundle.contest, enrollment=bundle.enrollment,
    ):
        raise ArchiveAuthError('NOT_FOUND')
    return bundle.contest.exam_settings, bundle


def checked_manifest(bundle, status):
    manifest = bundle.manifest
    if (bundle.status != status or not isinstance(manifest, dict) or
            any(manifest.get(key) != value for key, value in (
                ('contest_id', bundle.contest_id), ('enrollment_id', str(bundle.enrollment_id)),
                ('mode', bundle.mode), ('template_version', bundle.template_version),
                ('policy_version', bundle.policy_version), ('canonical_version', bundle.canonicalizer_version),
            )) or bundle.selection_digest != digest_json(manifest)):
        raise ArchiveAuthError('CONFIRMATION_CHALLENGE_INVALID')
    return manifest


def frozen_review_manifest(bundle):
    return checked_manifest(bundle, ExamSelectionBundle.BundleStatus.FROZEN)


def review_sources(bundle, manifest):
    """Read only the accepted source bytes, in frozen manifest order."""
    items = list(bundle.items.select_related('snapshot').order_by('ordinal'))
    pins = [row for row in manifest['problems'] if row['status'] == 'INCLUDED']
    if not pins or len(pins) != len(items):
        raise ArchiveAuthError('INVALID_SELECTION')

    sources = {}
    for pin, item in zip(pins, items):
        snapshot = item.snapshot
        data = snapshot.source_bytes
        if (item.ordinal != pin['ordinal'] or item.problem_id != pin['problem_id'] or
                item.submission_id != pin['submission_id'] or item.source_sha256 != pin['source_sha256'] or
                snapshot.contest_id != bundle.contest_id or snapshot.profile_id != bundle.enrollment.profile_id or
                snapshot.submission_id != item.submission_id or snapshot.problem_id != item.problem_id or
                snapshot.source_sha256 != item.source_sha256 or data is None or
                len(data) != snapshot.byte_length or len(data) != pin['source_byte_length'] or
                hashlib.sha256(data).hexdigest() != item.source_sha256):
            raise ArchiveAuthError('INVALID_SELECTION')
        try:
            sources[item.ordinal] = bytes(data).decode('utf-8')
        except UnicodeDecodeError:
            raise ArchiveAuthError('INVALID_SELECTION') from None
    return sources
