import hashlib
import json
from datetime import timedelta, timezone as utc_timezone

from django.db import transaction
from django.utils import timezone

from examintegrity.audit_wire import AuditIntegrityError
from examintegrity.models import ExamAuditChainHead, ExamAuditEvent, ExamAuditOutbox


def canonical_json(data):
    """Version 1 archive profile: UTF-8 JSON, sorted keys, no whitespace or non-finite numbers."""
    return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')


def digest_json(data):
    return hashlib.sha256(canonical_json(data)).hexdigest()


def event_digest_v1(event):
    content = {
        'version': 'v1', 'actor_id': event.actor_id, 'aggregate_type': event.aggregate_type,
        'aggregate_id': event.aggregate_id, 'event_type': event.event_type,
        'timestamp': event.timestamp.astimezone(utc_timezone.utc).isoformat(), 'prev_hash': event.prev_hash,
        'payload': event.sanitized_details,
    }
    if event.event_type == 'SOURCE_ACCEPTED':
        content['role_snapshot'] = event.role_snapshot
        return hashlib.sha256(json.dumps(content, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()
    return digest_json(content)


def audit_commitment(event):
    return digest_json({
        'version': 'audit-row-v1', 'event_id': str(event.pk), 'contest_id': event.contest_id,
        'room_id': str(event.room_id) if event.room_id is not None else None, 'actor_id': event.actor_id,
        'role_snapshot': event.role_snapshot, 'request_id': event.request_id, 'aggregate_type': event.aggregate_type,
        'aggregate_id': event.aggregate_id, 'event_type': event.event_type,
        'timestamp': event.timestamp.astimezone(utc_timezone.utc).isoformat(), 'prev_hash': event.prev_hash,
        'event_hash': event.event_hash, 'payload': event.sanitized_details,
    })


def aggregate_tip(events):
    parts = {}
    for event in events:
        if len(parts) == 50000:
            raise AuditIntegrityError('AUDIT_CHAIN_LIMIT')
        if event.prev_hash in parts or event.event_hash != event_digest_v1(event):
            raise AuditIntegrityError('AUDIT_CHAIN_INVALID')
        parts[event.prev_hash] = event
    previous = ''
    tail = None
    while previous in parts:
        tail = parts.pop(previous)
        previous = tail.event_hash
    if parts:
        raise AuditIntegrityError('AUDIT_CHAIN_INVALID')
    return tail


@transaction.atomic
def record_selection_event(*, contest_id, room_id, actor_id, aggregate_type, aggregate_id, event_type, details):
    scope = digest_json([contest_id, aggregate_type, aggregate_id])
    head, _ = ExamAuditChainHead.objects.select_for_update().get_or_create(scope=scope)
    previous_event = head.tip
    if previous_event is None:
        events = ExamAuditEvent.objects.filter(
            contest_id=contest_id, aggregate_type=aggregate_type, aggregate_id=aggregate_id,
        )
        previous_event = aggregate_tip(events.iterator(chunk_size=200))
    previous = previous_event.event_hash if previous_event else ''
    timestamp = timezone.now()
    if previous_event is not None:
        timestamp = max(timestamp, previous_event.timestamp + timedelta(microseconds=1))
    payload = dict(details, room_id=str(room_id))
    event = ExamAuditEvent.objects.create(
        contest_id=contest_id, room_id=room_id, actor_id=actor_id, aggregate_type=aggregate_type,
        aggregate_id=aggregate_id, event_type=event_type, timestamp=timestamp, sanitized_details=payload,
        prev_hash=previous, event_hash=digest_json({
            'version': 'v1', 'actor_id': actor_id, 'aggregate_type': aggregate_type, 'aggregate_id': aggregate_id,
            'event_type': event_type, 'timestamp': timestamp.astimezone(utc_timezone.utc).isoformat(),
            'prev_hash': previous, 'payload': payload,
        }),
    )
    ExamAuditOutbox.objects.create(event=event)
    head.tip = event
    head.save(update_fields=['tip'])
    return event
