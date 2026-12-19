import struct
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from django.conf import settings

from examintegrity.pdf_profiles import MAX_HTML_BYTES, MAX_INK_BYTES, MAX_PAGES, MAX_PDF_BYTES, PdfRenderError, \
    RENDER_TIMEOUT_SECONDS

_CHILD = Path(__file__).with_name('pdf_renderer.py').resolve()
_CHILD_ERRORS = {b'ASSET_DENIED', b'FONT_MISMATCH', b'PAGE_LIMIT', b'PDF_LIMIT', b'RENDERER_MISMATCH',
                 b'ISOLATION_UNAVAILABLE', b'UNSUPPORTED_GLYPH'}


def renderer_enabled():
    return bool(getattr(settings, 'EXAM_ARCHIVE_PDF_PYTHON', ''))


def render_pdf(html, ink=b''):
    executable = Path(getattr(settings, 'EXAM_ARCHIVE_PDF_PYTHON', ''))
    if not executable.is_absolute() or not executable.is_file():
        raise PdfRenderError('RENDERER_UNAVAILABLE')
    markup = html.encode('utf-8')
    if len(markup) > MAX_HTML_BYTES or len(ink) > MAX_INK_BYTES:
        raise PdfRenderError('SOURCE_LIMIT')
    payload = struct.pack('!I', len(markup)) + markup + ink
    with TemporaryDirectory(prefix='lhpoj-archive-render-') as work:
        env = {'HOME': work, 'XDG_CACHE_HOME': work, 'LANG': 'C.UTF-8', 'PATH': '/usr/bin:/bin'}
        try:
            response = subprocess.run(
                [str(executable), '-s', str(_CHILD)], input=payload, capture_output=True, cwd=work, env=env,
                timeout=RENDER_TIMEOUT_SECONDS, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise PdfRenderError('RENDER_PROCESS') from error
    if response.returncode:
        code = response.stderr.strip()
        raise PdfRenderError(code.decode('ascii') if code in _CHILD_ERRORS else 'RENDER_PROCESS')
    if len(response.stdout) < 4:
        raise PdfRenderError('RENDER_PROCESS')
    pages, = struct.unpack('!I', response.stdout[:4])
    pdf = response.stdout[4:]
    if not 0 < pages <= MAX_PAGES or not pdf.startswith(b'%PDF-') or len(pdf) > MAX_PDF_BYTES:
        raise PdfRenderError('RENDER_PROCESS')
    return pdf, pages
