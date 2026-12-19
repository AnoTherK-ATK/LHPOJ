"""Independent audit authority with a create-only checkpoint ledger."""

import argparse
import fcntl
import json
import os
import signal
import socket
import stat
import struct
from pathlib import Path
from tempfile import NamedTemporaryFile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key

from examintegrity.audit_entries import checked_entries
from examintegrity.audit_wire import AuditIntegrityError, FORMAT, canonical_bytes, digest, now_text, sign_message, \
    valid_uuid, verify_message
from examintegrity.signing_protocol import read_frame, write_frame


class AnchorLedger:
    def __init__(self, directory, namespace, private_key):
        self.directory = directory
        self.namespace = namespace
        self.key = private_key
        self.records = []
        self.members = {}
        self.failed = False
        for number, path in enumerate(sorted(directory.glob('*.checkpoint')), 1):
            if path != self.path(number):
                raise AuditIntegrityError('ANCHOR_LEDGER_GAP')
            _, body = self.read_stored(number)
            self.record(body)

    def path(self, number):
        return self.directory / f'{number:016d}.checkpoint'

    def tip(self):
        return self.records[-1] if self.records else ''

    def read_stored(self, number):
        try:
            with os.fdopen(os.open(self.path(number), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as file:
                mode = os.fstat(file.fileno()).st_mode
                if not stat.S_ISREG(mode) or mode & 0o077:
                    raise ValueError
                data = file.read(32769)
            if len(data) > 32768:
                raise ValueError
            message = json.loads(data)
            body = verify_message(self.key.public_key(), message)
            if number <= len(self.records) and digest(body) != self.records[number - 1]:
                raise ValueError
        except (OSError, ValueError, AuditIntegrityError) as error:
            self.failed = True
            raise AuditIntegrityError('ANCHOR_STORAGE_INVALID') from error
        return message, body

    def record(self, body):
        number = len(self.records) + 1
        if (body.get('format') != FORMAT or body.get('namespace') != self.namespace or
                body.get('number') != number or body.get('previous') != self.tip()):
            raise AuditIntegrityError('ANCHOR_LEDGER_INVALID')
        for event_id, sha in checked_entries(body['entries']):
            if event_id in self.members:
                raise AuditIntegrityError('ANCHOR_LEDGER_INVALID')
            self.members[event_id] = (sha, number)
        self.records.append(digest(body))

    def append(self, entries):
        missing = []
        for event_id, sha in entries:
            prior = self.members.get(event_id)
            if prior is None:
                missing.append([event_id, sha])
            elif prior[0] != sha:
                raise AuditIntegrityError('ANCHOR_EVENT_CONFLICT')
        if not missing:
            return
        body = {
            'format': FORMAT, 'namespace': self.namespace, 'number': len(self.records) + 1,
            'previous': self.tip(), 'entries': missing, 'accepted_utc': now_text(),
        }
        message = sign_message(self.key, body)
        with NamedTemporaryFile(dir=self.directory) as file:
            file.write(canonical_bytes(message))
            file.flush()
            os.fsync(file.fileno())
            # A successful link never replaces an independently committed checkpoint.
            os.link(file.name, self.path(body['number']))
            directory_fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        self.record(body)

    def respond(self, query, *, can_append):
        operation = query.get('operation')
        nonce = query.get('nonce')
        if not valid_uuid(nonce) or query.get('namespace') != self.namespace:
            raise AuditIntegrityError('ANCHOR_REQUEST_INVALID')
        response = {'format': FORMAT, 'namespace': self.namespace, 'nonce': nonce, 'observed_utc': now_text(),
                    'operation': operation}
        try:
            if not can_append and operation not in ('head', 'observe', 'read'):
                raise AuditIntegrityError('ANCHOR_OPERATION_FORBIDDEN')
            if self.failed:
                raise AuditIntegrityError('ANCHOR_STORAGE_INVALID')
            if self.records:
                self.read_stored(len(self.records))
            if operation in ('append', 'observe'):
                entries = checked_entries(query['entries'])
                if operation == 'append':
                    self.append(entries)
                response['matches'] = [
                    [event_id, *self.members[event_id]] for event_id, _ in entries if event_id in self.members
                ]
                for position in {entry[2] for entry in response['matches']}:
                    self.read_stored(position)
            elif operation == 'read':
                number = query.get('number')
                if type(number) is not int or not 1 <= number <= len(self.records):
                    raise AuditIntegrityError('ANCHOR_CHECKPOINT_MISSING')
                response['checkpoint'], _ = self.read_stored(number)
            elif operation != 'head':
                raise AuditIntegrityError('ANCHOR_REQUEST_INVALID')
        except AuditIntegrityError as error:
            response['error'] = error.code
        response.update(number=len(self.records), tip=self.tip())
        return sign_message(self.key, response)


def load_key(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as file:
        metadata = os.fstat(file.fileno())
        if (metadata.st_uid != os.geteuid() or not stat.S_ISREG(metadata.st_mode) or metadata.st_mode & 0o077 or
                not 0 < metadata.st_size <= 8192):
            raise AuditIntegrityError('ANCHOR_KEY_PERMISSIONS')
        key = load_pem_private_key(file.read(8193), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise AuditIntegrityError('ANCHOR_KEY_INVALID')
    return key


def serve(listener, ledger, writer_uids, reader_uids):
    while True:
        connection, _ = listener.accept()
        with connection:
            connection.settimeout(8)
            _, uid, _ = struct.unpack('iII', connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            can_append = uid in writer_uids
            if not can_append and uid not in reader_uids:
                continue
            try:
                with connection.makefile('rwb') as stream:
                    query, body = read_frame(stream)
                    if not body:
                        write_frame(stream, ledger.respond(query, can_append=can_append), b'')
                        stream.flush()
            except (ValueError, KeyError, AuditIntegrityError, BrokenPipeError, TimeoutError, ConnectionResetError):
                continue


def remove_stale_socket(path):
    try:
        entry = path.lstat()
    except FileNotFoundError:
        return
    if not stat.S_ISSOCK(entry.st_mode) or entry.st_uid != os.geteuid():
        raise AuditIntegrityError('ANCHOR_PERMISSIONS')
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
        probe.settimeout(1)
        try:
            probe.connect(str(path))
        except ConnectionRefusedError:
            path.unlink()
            return
    raise AuditIntegrityError('ANCHOR_ALREADY_RUNNING')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--namespace', required=True)
    parser.add_argument('--key', type=Path, required=True)
    parser.add_argument('--directory', type=Path, required=True)
    parser.add_argument('--socket', type=Path, required=True)
    parser.add_argument('--uid', action='append', type=int, required=True, help='allow append and checkpoint reads')
    parser.add_argument('--read-uid', action='append', type=int, default=[], help='allow only head, observe and read')
    args = parser.parse_args()
    writer_uids = set(args.uid)
    reader_uids = set(args.read_uid)
    if any(not 0 <= uid < 0xffffffff for uid in writer_uids | reader_uids):
        parser.error('UIDs must be valid Linux user IDs')
    if writer_uids & reader_uids:
        parser.error('--uid and --read-uid must identify different users')
    os.umask(0o077)
    directory_stat = args.directory.lstat()
    socket_parent = args.socket.parent.stat()
    if (not valid_uuid(args.namespace) or not args.socket.is_absolute() or
            not stat.S_ISDIR(directory_stat.st_mode) or directory_stat.st_mode & 0o077 or
            directory_stat.st_uid != os.geteuid() or socket_parent.st_uid != os.geteuid() or
            socket_parent.st_mode & 0o022):
        raise AuditIntegrityError('ANCHOR_PERMISSIONS')

    def terminate(signum, frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, terminate)
    with (args.directory / '.lock').open('ab') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        ledger = AnchorLedger(args.directory, args.namespace, load_key(args.key))
        remove_stale_socket(args.socket)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            listener.bind(str(args.socket))
            try:
                args.socket.chmod(0o660)
                listener.listen(8)
                serve(listener, ledger, writer_uids, reader_uids)
            finally:
                args.socket.unlink()


if __name__ == '__main__':
    main()
