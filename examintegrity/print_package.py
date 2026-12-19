import base64
import hashlib
import json
import zipfile
from contextlib import contextmanager
from datetime import timezone
from importlib import import_module
from tempfile import TemporaryFile
from uuid import UUID

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from django.conf import settings

from examintegrity.selection_audit import canonical_json
from examintegrity.signing_contract import MAX_SIGNED_BYTES, fingerprint, is_digest

MANIFEST_VERSION = 'lhpoj-print-manifest-v1'
DOMAIN_PREFIX = b'LHPOJ Print Manifest v1\x00'
MAX_ITEMS = 500
MAX_MANIFEST_BYTES = 3 * 1024 * 1024
MAX_ZIP_BYTES = MAX_ITEMS * MAX_SIGNED_BYTES + 4 * 1024 * 1024
MAX_CENTRAL_DIRECTORY = 256 * 1024
_CHUNK = 65536
_CORRUPT = 'ARTIFACT_INTEGRITY_FAILED'
_MANIFEST = 'manifest.json'
_SIGNATURE = 'manifest.sig'


class PrintPackageError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def get_print_package_adapter():
    name = getattr(settings, 'EXAM_ARCHIVE_PRINT_PACKAGE_ADAPTER', '')
    if not isinstance(name, str) or not name:
        raise PrintPackageError('PRINT_PACKAGE_UNAVAILABLE')
    try:
        adapter = import_module(name)
    except (ImportError, ValueError):
        raise PrintPackageError('PRINT_PACKAGE_UNAVAILABLE') from None
    if not all(callable(getattr(adapter, method, None))
               for method in ('sign_manifest', 'publish_package', 'open_package')):
        raise PrintPackageError('PRINT_PACKAGE_UNAVAILABLE')
    return adapter


def _public_key():
    try:
        pin = base64.b64decode(getattr(settings, 'EXAM_ARCHIVE_PRINT_MANIFEST_PUBLIC_KEY', ''), validate=True)
        return Ed25519PublicKey.from_public_bytes(pin)
    except (TypeError, ValueError):
        raise PrintPackageError('PRINT_SIGNER_UNAVAILABLE') from None


def _pdf_name(ordinal, artifact_id):
    return f'{ordinal:04d}_{UUID(str(artifact_id))}.pdf'


def _item_manifest(ordinal, item, artifact, pdf):
    if ((item.ordinal, item.artifact_id, item.pinned_artifact_version) != (ordinal, artifact.pk, artifact.version) or
            not 1 <= ordinal <= MAX_ITEMS or not pdf.startswith(b'%PDF-') or len(pdf) > MAX_SIGNED_BYTES or
            fingerprint(pdf) != item.pinned_pdf_sha256 or artifact.pdf_sha256 != item.pinned_pdf_sha256):
        raise PrintPackageError(_CORRUPT)
    rows = [row for row in artifact.bundle.manifest['problems'] if row['status'] == 'INCLUDED']
    return {
        'ordinal': ordinal, 'artifact_id': str(item.artifact_id), 'version': artifact.version,
        'pdf_sha256': item.pinned_pdf_sha256, 'pdf_member_name': _pdf_name(ordinal, artifact.pk),
        'candidate_exam_number': item.candidate_exam_number, 'problem_scope': item.problem_scope_snapshot,
        'page_count': artifact.page_count, 'copies': item.copies,
        'submission_ids': [row['submission_id'] for row in rows],
        'source_sha256_list': [row['source_sha256'] for row in rows],
    }


def _digest_stream(stream, limit, *, copy_to=None):
    digest = hashlib.sha256()
    size = 0
    for chunk in iter(lambda: stream.read(_CHUNK), b''):
        size += len(chunk)
        if size > limit:
            raise PrintPackageError(_CORRUPT)
        digest.update(chunk)
        if copy_to is not None:
            copy_to.write(chunk)
    return digest.hexdigest()


def _verify_signature(public_key, encoded, signature):
    if not isinstance(signature, bytes) or len(signature) != 64:
        raise PrintPackageError(_CORRUPT)
    try:
        public_key.verify(signature, DOMAIN_PREFIX + encoded)
    except InvalidSignature:
        raise PrintPackageError(_CORRUPT) from None


@contextmanager
def build_print_package(job, verified_items):
    adapter = get_print_package_adapter()
    public_key = _public_key()
    rows = []
    with TemporaryFile() as stream:
        with zipfile.ZipFile(stream, 'w', allowZip64=True) as archive:
            for ordinal, (item, artifact, pdf) in enumerate(verified_items, 1):
                entry = _item_manifest(ordinal, item, artifact, pdf)
                archive.writestr(zipfile.ZipInfo(entry['pdf_member_name']), pdf)
                rows.append(entry)
            if not rows:
                raise PrintPackageError(_CORRUPT)
            manifest = canonical_json({
                'version': MANIFEST_VERSION, 'job_id': str(job.pk), 'contest_key': job.contest.key,
                'room_code': job.room.room_code, 'created_at': job.created_at.astimezone(timezone.utc).isoformat(),
                'items': rows,
            })
            if len(manifest) > MAX_MANIFEST_BYTES:
                raise PrintPackageError(_CORRUPT)
            try:
                signature = adapter.sign_manifest(DOMAIN_PREFIX + manifest)
            except Exception:
                raise PrintPackageError('PRINT_SIGNER_UNAVAILABLE') from None
            _verify_signature(public_key, manifest, signature)
            archive.writestr(zipfile.ZipInfo(_MANIFEST), manifest)
            archive.writestr(zipfile.ZipInfo(_SIGNATURE), signature)
        stream.seek(0)
        checksum = _digest_stream(stream, MAX_ZIP_BYTES)
        stream.seek(0)
        yield stream, checksum, fingerprint(manifest)


def _archive_manifest(stream, manifest_sha256):
    public_key = _public_key()
    stream.seek(0)
    try:
        # Bound what ZipFile will allocate before it reads the central directory, including ZIP64.
        directory = zipfile._EndRecData(stream)
        if (directory is None or not 3 <= directory[zipfile._ECD_ENTRIES_TOTAL] <= MAX_ITEMS + 2 or
                not 0 < directory[zipfile._ECD_SIZE] <= MAX_CENTRAL_DIRECTORY):
            raise PrintPackageError(_CORRUPT)
        with zipfile.ZipFile(stream, 'r') as archive:
            files = archive.infolist()
            if (not 3 <= len(files) <= MAX_ITEMS + 2 or
                    [entry.filename for entry in files[-2:]] != [_MANIFEST, _SIGNATURE] or
                    not 0 < files[-2].file_size <= MAX_MANIFEST_BYTES or files[-1].file_size != 64 or
                    any(entry.compress_type != zipfile.ZIP_STORED or entry.compress_size != entry.file_size
                        for entry in files)):
                raise PrintPackageError(_CORRUPT)
            encoded = archive.read(files[-2])
            if fingerprint(encoded) != manifest_sha256:
                raise PrintPackageError(_CORRUPT)
            _verify_signature(public_key, encoded, archive.read(files[-1]))
            manifest = json.loads(encoded)
            items = manifest['items']
            if (manifest['version'] != MANIFEST_VERSION or canonical_json(manifest) != encoded or
                    not isinstance(items, list) or len(items) != len(files) - 2):
                raise PrintPackageError(_CORRUPT)
            artifact_ids = set()
            for ordinal, (entry, item) in enumerate(zip(files, items), 1):
                artifact_id = item['artifact_id']
                if (item['ordinal'] != ordinal or artifact_id in artifact_ids or
                        entry.filename != item['pdf_member_name'] or
                        entry.filename != _pdf_name(ordinal, artifact_id) or
                        not 0 < entry.file_size <= MAX_SIGNED_BYTES or not is_digest(item['pdf_sha256'])):
                    raise PrintPackageError(_CORRUPT)
                artifact_ids.add(artifact_id)
                with archive.open(entry) as original:
                    if _digest_stream(original, MAX_SIGNED_BYTES) != item['pdf_sha256']:
                        raise PrintPackageError(_CORRUPT)
    except (KeyError, ValueError, TypeError, RuntimeError, zipfile.BadZipFile):
        raise PrintPackageError(_CORRUPT) from None
    stream.seek(0)
    return manifest


@contextmanager
def open_verified_print_package(ref, *, zip_sha256, manifest_sha256):
    adapter = get_print_package_adapter()
    with TemporaryFile() as stream:
        try:
            with adapter.open_package(ref) as storage:
                verified = _digest_stream(storage, MAX_ZIP_BYTES, copy_to=stream)
        except OSError:
            raise PrintPackageError('PRINT_STORAGE_UNAVAILABLE') from None
        if verified != zip_sha256:
            raise PrintPackageError(_CORRUPT)
        yield stream, _archive_manifest(stream, manifest_sha256)
