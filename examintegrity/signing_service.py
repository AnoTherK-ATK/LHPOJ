"""Offline test signing service. Deploy its credential files under the signer principal."""

import argparse
import io
import json
import logging
import os
import socket
import stat
import struct
from contextlib import contextmanager
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path

from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
from pyhanko.sign import signers
from pyhanko.sign.fields import SigSeedSubFilter
from signing_contract import FIELD_NAME, MAX_SIGNED_BYTES, PYHANKO_VERSION, SIGN_TIMEOUT, SigningError, TEST_REALM, \
    fingerprint, signing_envelope
from signing_pdf import prepare_pdf
from signing_protocol import read_frame, write_frame


@contextmanager
def private_file(path):
    path = Path(path)
    if not path.is_absolute():
        raise SigningError('SIGNER_UNAVAILABLE')
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as file:
        info = os.fstat(file.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077 or
                not 0 < info.st_size <= 131072):
            raise SigningError('SIGNER_UNAVAILABLE')
        yield file


def sign(request, unsigned, credentials):
    signing_envelope(request, unsigned)
    credential = credentials.get(request['key_ref'])
    if credential is None:
        raise SigningError('KEY_UNKNOWN')
    if any(request[field] != credential.get(field) for field in (
        'realm', 'mode', 'owner_scope', 'profile_version', 'cert_fingerprint', 'policy_sha256',
    )):
        raise SigningError('PROFILE_MISMATCH')
    with private_file(credential['key_file']) as key_file:
        signer = signers.SimpleSigner.load(
            key_file=f'/proc/self/fd/{key_file.fileno()}', cert_file=credential['cert_file'],
            ca_chain_files=credential.get('chain_files', ()),
        )
    if signer is None:
        raise SigningError('SIGNER_UNAVAILABLE')
    if fingerprint(signer.signing_cert.dump()) != request['cert_fingerprint']:
        raise SigningError('PROFILE_MISMATCH')
    now = datetime.now(timezone.utc)
    validity = signer.signing_cert['tbs_certificate']['validity']
    if not validity['not_before'].native <= now < validity['not_after'].native:
        raise SigningError('CERTIFICATE_TIME')
    prepared = prepare_pdf(unsigned)
    output = io.BytesIO()
    metadata = signers.PdfSignatureMetadata(field_name=FIELD_NAME, md_algorithm='sha256',
                                            subfilter=SigSeedSubFilter.PADES)
    signers.PdfSigner(metadata, signer).sign_pdf(
        IncrementalPdfFileWriter(io.BytesIO(prepared)), existing_fields_only=True, output=output,
    )
    signed = output.getvalue()
    if len(signed) > MAX_SIGNED_BYTES:
        raise SigningError('SIGNER_UNAVAILABLE')
    return signed


def serve_connection(connection, config):
    connection.settimeout(SIGN_TIMEOUT)
    _, uid, _ = struct.unpack('3i', connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    if uid not in config['allowed_uids']:
        return
    with connection.makefile('rwb') as pipe:
        request, unsigned = read_frame(pipe)
        operation = request.get('operation')
        try:
            signed = sign(request, unsigned, config['credentials'])
            reply = {'operation': operation, 'ok': True}
        except SigningError as error:
            signed, reply = b'', {'operation': operation, 'ok': False, 'error': error.code}
        except Exception:
            signed, reply = b'', {'operation': operation, 'ok': False, 'error': 'SIGNER_UNAVAILABLE'}
        write_frame(pipe, reply, signed)
        pipe.flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True, type=Path)
    parser.add_argument('--socket', required=True, type=Path)
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    os.umask(0o077)
    with private_file(args.config) as file:
        config = json.load(file)
    parent = args.socket.parent.stat()
    if (version('pyHanko') != PYHANKO_VERSION or config.get('realm') != TEST_REALM or
            not config.get('allowed_uids') or not args.socket.is_absolute() or
            parent.st_uid != os.geteuid() or parent.st_mode & 0o022):
        return 2
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
        server.bind(str(args.socket))
        try:
            args.socket.chmod(0o660)
            server.listen(8)
            while True:
                connection, _ = server.accept()
                with connection:
                    try:
                        serve_connection(connection, config)
                    except (OSError, ValueError):
                        continue
        finally:
            args.socket.unlink()


if __name__ == '__main__':
    raise SystemExit(main())
