import logging
from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from examintegrity.audit_anchor import AuditAnchor
from examintegrity.audit_wire import AuditIntegrityError
from examintegrity.models import ExamAuditEvent, ExamAuditOutbox, ExamIntegrityIncident
from examintegrity.selection_audit import aggregate_tip, audit_commitment, digest_json

logger = logging.getLogger(__name__)
Status = ExamAuditOutbox.OutboxDeliveryStatus
LEASE = timedelta(seconds=90)


def record_incident(code, *, contest_id=None, target_kind='archive', target_id=''):
    scope = {'contest_id': contest_id, 'target_kind': target_kind, 'target_id': str(target_id), 'code': code}
    incident, created = ExamIntegrityIncident.objects.get_or_create(
        fingerprint=digest_json(scope), defaults=dict(scope, detected_at=timezone.now()),
    )
    if created:
        logger.critical('Exam archive integrity HOLD %s contest=%s code=%s', incident.pk, contest_id, code)
    return incident


@transaction.atomic
def claim_delivery():
    now = timezone.now()
    ready = ExamAuditOutbox.objects.exclude(delivery_status=Status.DELIVERED).filter(
        Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=now),
    ).order_by('next_attempt_at', 'pk')
    rows = list(ready.select_for_update()[:100])
    for row in rows:
        row.attempts += 1
        row.next_attempt_at = now + LEASE
        row.delivery_status = Status.PENDING
    ExamAuditOutbox.objects.bulk_update(rows, ['attempts', 'next_attempt_at', 'delivery_status'])
    return rows


def require_matches(reply, entries):
    matches = {}
    expected = dict(entries)
    observed = reply.get('matches')
    if not isinstance(observed, list):
        raise AuditIntegrityError('ANCHOR_PROOF_INVALID')
    for match in observed:
        if (not isinstance(match, list) or len(match) != 3 or not isinstance(match[0], str) or
                match[0] in matches or type(match[2]) is not int or not 1 <= match[2] <= reply['number']):
            raise AuditIntegrityError('ANCHOR_PROOF_INVALID')
        event_id, sha, position = match
        if event_id not in expected or expected[event_id] != sha:
            raise AuditIntegrityError('ANCHOR_EVENT_CONFLICT')
        matches[event_id] = position
    if matches.keys() != expected.keys():
        raise AuditIntegrityError('AUDIT_EVENTS_PENDING')
    return matches


def _delivery_entries(rows):
    scopes = set()
    events = ExamAuditEvent.objects.in_bulk(row.event_id for row in rows)
    entries = []
    for row in rows:
        event = events.get(row.event_id)
        if event is None:
            raise AuditIntegrityError('AUDIT_EVENT_MISSING')
        scope = (event.contest_id, event.aggregate_type, event.aggregate_id)
        if scope not in scopes:
            chain = ExamAuditEvent.objects.filter(contest_id=scope[0], aggregate_type=scope[1], aggregate_id=scope[2])
            aggregate_tip(chain.order_by('pk')[:50001].iterator(chunk_size=200))
            scopes.add(scope)
        entries.append([str(event.pk), audit_commitment(event)])
    return sorted(entries)


def _complete_delivery(rows, *, references=None, error=''):
    now = timezone.now()
    completed = 0
    for row in rows:
        state = {'delivery_status': Status.DELIVERED, 'next_attempt_at': None, 'last_error': ''}
        if references is None:
            delay = timedelta(seconds=min(900, 30 * 2 ** min(row.attempts - 1, 5)))
            state = {'delivery_status': Status.PENDING, 'last_error': error, 'next_attempt_at': now + delay}
        else:
            state['anchor_reference'] = references[str(row.event_id)]
        completed += ExamAuditOutbox.objects.filter(
            pk=row.pk, attempts=row.attempts, delivery_status=Status.PENDING, next_attempt_at__gt=now,
        ).update(**state)
    return completed


def deliver_audit_batch():
    rows = claim_delivery()
    if not rows:
        return 0
    try:
        anchor = AuditAnchor()
        entries = _delivery_entries(rows)
        require_matches(anchor.query('append', entries=entries), entries)
        observed = anchor.query('observe', entries=entries)
        matches = require_matches(observed, entries)
    except AuditIntegrityError as error:
        _complete_delivery(rows, error=error.code)
        if error.code in ('ANCHOR_EVENT_CONFLICT', 'ANCHOR_STORAGE_INVALID', 'AUDIT_CHAIN_INVALID',
                          'AUDIT_CHAIN_LIMIT', 'AUDIT_EVENT_MISSING'):
            record_incident(error.code)
        else:
            logger.error('Exam archive audit delivery pending code=%s', error.code)
        return 0
    references = {key: f'{anchor.namespace}:{number}' for key, number in matches.items()}
    return _complete_delivery(rows, references=references)
