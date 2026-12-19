import os
from contextlib import contextmanager
from pathlib import Path
from tempfile import gettempdir
from urllib.parse import urlencode

from django.http import HttpResponse
from django.urls import reverse

from examintegrity.confirmation_auth import ArchiveAuthError
from examintegrity.pdf_document import pdf_html, pdf_template, source_context_hash, source_document
from examintegrity.pdf_profiles import PdfRenderError
from examintegrity.pdf_runner import render_pdf, renderer_enabled

_SESSION_PREVIEW = 'archive_pdf_preview'
_CONTENT_LIMITS = {'SOURCE_LIMIT', 'PAGE_LIMIT', 'PDF_LIMIT', 'UNSUPPORTED_GLYPH'}


@contextmanager
def preview_slot():
    # Linux flock bounds previews across web processes sharing the same effective UID.
    import fcntl

    uid = os.geteuid()
    directory = Path(gettempdir()) / f'lhpoj-archive-preview-{uid}'
    directory.mkdir(mode=0o700, exist_ok=True)
    if directory.is_symlink() or directory.stat().st_uid != uid or directory.stat().st_mode & 0o077:
        raise ArchiveAuthError('PDF_PREVIEW_UNAVAILABLE')
    for slot in range(2):
        fd = os.open(directory / str(slot), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                continue
            yield
            return
        finally:
            os.close(fd)
    raise ArchiveAuthError('PDF_PREVIEW_UNAVAILABLE')


def pdf_preview_url(bundle, *, proctor=False):
    if not renderer_enabled():
        return ''
    name = 'exam_archive_assisted_pdf_preview' if proctor else 'exam_archive_candidate_pdf_preview'
    path = reverse(name, args=[bundle.contest.key, bundle.pk])
    return f'{path}?{urlencode({"digest": bundle.selection_digest})}'


def preview_info(request, bundle):
    return request.session.get(_SESSION_PREVIEW, {}).get(str(bundle.pk), {})


def require_pdf_preview(request, bundle):
    if not renderer_enabled():
        return {}
    proof = preview_info(request, bundle)
    if proof.get('digest') != bundle.selection_digest or not proof.get('pages'):
        raise ArchiveAuthError('PDF_PREVIEW_REQUIRED')
    try:
        _, template_hash = pdf_template(bundle.template_version)
        document, problems = source_document(bundle)
    except PdfRenderError as error:
        raise ArchiveAuthError(_preview_error(error)) from None
    if (proof.get('template_sha256') != template_hash or
            proof.get('context_sha256') != source_context_hash(document, problems, template_hash)):
        raise ArchiveAuthError('PDF_PREVIEW_REQUIRED')
    return proof


def preview_audit_fields(proof):
    if not proof:
        return {}
    return {'preview_template_sha256': proof['template_sha256'], 'preview_context_sha256': proof['context_sha256'],
            'preview_page_count': proof['pages']}


def _preview_error(error):
    return 'PDF_PREVIEW_CONTENT_LIMIT' if error.code in _CONTENT_LIMITS else 'PDF_PREVIEW_UNAVAILABLE'


def serve_pdf_preview(request, bundle, reauthorize):
    if not renderer_enabled():
        raise ArchiveAuthError('NOT_FOUND')
    if request.GET.get('digest') != bundle.selection_digest:
        raise ArchiveAuthError('CONFIRMATION_CHALLENGE_INVALID')
    try:
        with preview_slot():
            markup, ink, template_hash, context_hash = pdf_html(bundle)
            pdf, pages = render_pdf(markup, ink)
    except PdfRenderError as error:
        raise ArchiveAuthError(_preview_error(error)) from None
    except (ImportError, OSError):
        raise ArchiveAuthError('PDF_PREVIEW_UNAVAILABLE') from None
    reauthorize()
    previews = request.session.get(_SESSION_PREVIEW, {})
    previews.pop(str(bundle.pk), None)
    previews[str(bundle.pk)] = {
        'digest': bundle.selection_digest, 'template_sha256': template_hash,
        'context_sha256': context_hash, 'pages': pages,
    }
    request.session[_SESSION_PREVIEW] = dict(list(previews.items())[-8:])
    return HttpResponse(pdf, content_type='application/pdf', headers={
        'Content-Disposition': 'inline; filename="exam-archive-preview.pdf"',
        'X-Archive-Page-Count': str(pages),
        'X-Content-Type-Options': 'nosniff',
    })
