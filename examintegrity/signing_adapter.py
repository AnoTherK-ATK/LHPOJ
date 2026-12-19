import io
import os
import socket
import stat
import struct
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from django.conf import settings

from examintegrity.signing_contract import SIGN_TIMEOUT, SigningError
from examintegrity.signing_protocol import read_frame, write_frame

_VERIFIER = Path(__file__).with_name('signing_verify.py').resolve()
_SERVICE_ERRORS = {'KEY_UNKNOWN', 'PROFILE_MISMATCH', 'CERTIFICATE_TIME', 'SIGNER_UNAVAILABLE',
                   'INVALID_REQUEST', 'INVALID_UNSIGNED_PDF', 'UNSIGNED_MISMATCH'}


def signing_enabled():
    return bool(
        getattr(settings, 'EXAM_ARCHIVE_TEST_SIGNING_ENABLED', False) and
        getattr(settings, 'EXAM_ARCHIVE_SIGNER_SOCKET', '') and
        getattr(settings, 'EXAM_ARCHIVE_SIGNER_UID', None) is not None and
        getattr(settings, 'EXAM_ARCHIVE_VERIFIER_PYTHON', ''),
    )


def _separate_signer_uid(uid):
    return (
        type(uid) is int and hasattr(os, 'geteuid') and
        (uid != os.geteuid() or getattr(settings, 'EXAM_ARCHIVE_TEST_SIGNING_ALLOW_SAME_UID', False))
    )


def sign_pdf(request, unsigned):
    try:
        path = Path(settings.EXAM_ARCHIVE_SIGNER_SOCKET)
        entry = path.lstat()
        uid = settings.EXAM_ARCHIVE_SIGNER_UID
        if (not _separate_signer_uid(uid) or not path.is_absolute() or
                not stat.S_ISSOCK(entry.st_mode) or entry.st_uid != uid):
            raise SigningError('SIGNER_UNAVAILABLE')
        if entry.st_mode & 0o007:
            raise SigningError('SIGNER_UNAVAILABLE')
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(SIGN_TIMEOUT)
            conn.connect(str(path))
            _, peer_uid, _ = struct.unpack('3i', conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if peer_uid != uid:
                raise SigningError('SIGNER_UNAVAILABLE')
            with conn.makefile('rwb') as pipe:
                write_frame(pipe, request, unsigned)
                pipe.flush()
                reply, signed = read_frame(pipe)
    except (OSError, ValueError, AttributeError) as error:
        raise SigningError('SIGNER_UNAVAILABLE') from error
    if reply.get('operation') != request['operation']:
        raise SigningError('SIGNER_PROTOCOL')
    if reply.get('ok') is not True or not signed:
        code = reply.get('error')
        raise SigningError(code if isinstance(code, str) and code in _SERVICE_ERRORS else 'SIGNER_PROTOCOL')
    return signed


def verify_pdf(request, unsigned, signed, policy, *, validation_utc=None):
    executable = Path(getattr(settings, 'EXAM_ARCHIVE_VERIFIER_PYTHON', ''))
    if not executable.is_absolute() or not executable.is_file():
        raise SigningError('VERIFIER_UNAVAILABLE')
    framed = io.BytesIO()
    frame = {'request': request, 'policy': policy}
    if validation_utc is not None:
        frame['validation_utc'] = validation_utc
    write_frame(framed, frame, unsigned)
    write_frame(framed, {}, signed)
    try:
        with TemporaryDirectory(prefix='lhpoj-archive-verify-') as work:
            reply = subprocess.run(
                [str(executable), '-s', str(_VERIFIER)], input=framed.getvalue(), capture_output=True,
                cwd=work, env={'HOME': work, 'PATH': os.defpath, 'LANG': 'C.UTF-8'}, check=False,
                timeout=SIGN_TIMEOUT,
            )
        if reply.returncode:
            raise SigningError('VERIFIER_UNAVAILABLE')
        response = io.BytesIO(reply.stdout)
        report, extra = read_frame(response)
        if extra or response.read(1):
            raise SigningError('VERIFIER_PROTOCOL')
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        raise SigningError('VERIFIER_UNAVAILABLE') from error
    return report
