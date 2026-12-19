import base64
import os
import socket
import stat
import struct
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from django.conf import settings

from examintegrity.audit_wire import AuditIntegrityError, FORMAT, valid_sha, valid_uuid, verify_message
from examintegrity.signing_protocol import read_frame, write_frame


def anchor_enabled():
    return bool(getattr(settings, 'EXAM_ARCHIVE_AUDIT_SOCKET', ''))


class AuditAnchor:
    def __init__(self):
        try:
            self.path = Path(settings.EXAM_ARCHIVE_AUDIT_SOCKET)
            self.uid = settings.EXAM_ARCHIVE_AUDIT_UID
            self.namespace = settings.EXAM_ARCHIVE_AUDIT_NAMESPACE
            self.key = Ed25519PublicKey.from_public_bytes(
                base64.b64decode(settings.EXAM_ARCHIVE_AUDIT_PUBLIC_KEY, validate=True),
            )
            socket_entry = self.path.lstat()
            if (not valid_uuid(self.namespace) or type(self.uid) is not int or
                    not self.path.is_absolute() or not stat.S_ISSOCK(socket_entry.st_mode) or
                    socket_entry.st_uid != self.uid or socket_entry.st_mode & 0o007 or
                    (self.uid == os.geteuid() and not settings.EXAM_ARCHIVE_AUDIT_ALLOW_SAME_UID)):
                raise ValueError
        except (OSError, AttributeError, TypeError, ValueError) as error:
            raise AuditIntegrityError('ANCHOR_UNAVAILABLE') from error

    def query(self, operation, **data):
        nonce = str(uuid4())
        request = dict(data, operation=operation, nonce=nonce, namespace=self.namespace)
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                connection.settimeout(10)
                connection.connect(str(self.path))
                _, uid, _ = struct.unpack('iII', connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
                if uid != self.uid:
                    raise OSError
                with connection.makefile('rwb') as stream:
                    write_frame(stream, request, b'')
                    stream.flush()
                    signed, extra = read_frame(stream)
            if extra:
                raise ValueError
        except (OSError, ValueError) as error:
            raise AuditIntegrityError('ANCHOR_UNAVAILABLE') from error

        body = verify_message(self.key, signed)
        if (body.get('format') != FORMAT or body.get('namespace') != self.namespace or
                body.get('nonce') != nonce or body.get('operation') != operation or
                type(body.get('number')) is not int or body['number'] < 0 or
                (not valid_sha(body.get('tip')) if body['number'] else body.get('tip') != '')):
            raise AuditIntegrityError('ANCHOR_PROOF_INVALID')
        try:
            observed = datetime.fromisoformat(body['observed_utc'])
            if abs(datetime.now(timezone.utc) - observed) > timedelta(seconds=60):
                raise ValueError
        except (KeyError, TypeError, ValueError) as error:
            raise AuditIntegrityError('ANCHOR_CLOCK_INVALID') from error
        if 'error' in body:
            code = body['error']
            if code not in ('ANCHOR_EVENT_CONFLICT', 'ANCHOR_CHECKPOINT_MISSING', 'ANCHOR_STORAGE_INVALID',
                            'ANCHOR_OPERATION_FORBIDDEN'):
                raise AuditIntegrityError('ANCHOR_PROOF_INVALID')
            raise AuditIntegrityError(code)
        return body

    def read(self, number):
        reply = self.query('read', number=number)
        body = verify_message(self.key, reply.get('checkpoint', {}))
        if (body.get('format') != FORMAT or body.get('namespace') != self.namespace or
                type(body.get('number')) is not int or body['number'] != number):
            raise AuditIntegrityError('ANCHOR_PROOF_INVALID')
        return body
