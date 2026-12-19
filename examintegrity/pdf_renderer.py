"""Render a framed internal request in the isolated PDF Python environment."""

import ctypes
import errno
import io
import logging
import os
import resource
import struct
import sys
from html.parser import HTMLParser
from pathlib import Path
from unicodedata import normalize

from pdf_profiles import ASSET_ORIGIN, FONT_SHA256, INK_URL, MAX_HTML_BYTES, MAX_INK_BYTES, MAX_PAGES, MAX_PDF_BYTES, \
    PdfRenderError, RENDERER_VERSION, hash_bytes


def deny_network():
    # The subprocess inherits only its stdin, stdout and stderr pipes.
    try:
        seccomp = ctypes.CDLL('libseccomp.so.2')
        seccomp.seccomp_init.argtypes = (ctypes.c_uint32,)
        seccomp.seccomp_init.restype = ctypes.c_void_p
        seccomp.seccomp_syscall_resolve_name.argtypes = (ctypes.c_char_p,)
        seccomp.seccomp_rule_add.argtypes = (ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint)
        seccomp.seccomp_load.argtypes = (ctypes.c_void_p,)
        seccomp.seccomp_release.argtypes = (ctypes.c_void_p,)
        seccomp.seccomp_release.restype = None
        policy = seccomp.seccomp_init(0x7fff0000)  # SCMP_ACT_ALLOW
        if not policy:
            raise PdfRenderError('ISOLATION_UNAVAILABLE')
        try:
            deny = 0x00050000 | errno.EPERM  # SCMP_ACT_ERRNO
            for name in (b'socket', b'socketpair', b'connect'):
                syscall = seccomp.seccomp_syscall_resolve_name(name)
                if syscall < 0 or seccomp.seccomp_rule_add(policy, deny, syscall, 0):
                    raise PdfRenderError('ISOLATION_UNAVAILABLE')
            if seccomp.seccomp_load(policy):
                raise PdfRenderError('ISOLATION_UNAVAILABLE')
        finally:
            seccomp.seccomp_release(policy)
    except (OSError, AttributeError) as error:
        raise PdfRenderError('ISOLATION_UNAVAILABLE') from error


class DocumentText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.in_body = False
        self.in_code = False
        self.characters = set()
        self.code_characters = set()

    def handle_starttag(self, tag, attrs):
        if tag == 'body':
            self.in_body = True
        elif tag == 'code':
            self.in_code = True

    def handle_endtag(self, tag):
        if tag == 'body':
            self.in_body = False
        elif tag == 'code':
            self.in_code = False

    def handle_data(self, data):
        if self.in_body:
            characters = self.code_characters if self.in_code else self.characters
            characters.update(ord(char) for char in data if char.isprintable())


def approved_fonts():
    font_directory = Path.cwd() / 'fonts'
    font_directory.mkdir()
    fonts = {}
    for name, digest in FONT_SHA256.items():
        data = (Path('/usr/share/fonts/truetype/dejavu') / name).read_bytes()
        if hash_bytes(data) != digest:
            raise PdfRenderError('FONT_MISMATCH')
        (font_directory / name).write_bytes(data)
        fonts[ASSET_ORIGIN + '/fonts/' + name] = (data, 'font/ttf')
    config = Path.cwd() / 'fonts.conf'
    config.write_text(
        '<fontconfig><dir prefix="cwd">fonts</dir><cachedir prefix="cwd">cache</cachedir></fontconfig>',
        encoding='utf-8',
    )
    os.environ['FONTCONFIG_FILE'] = str(config)
    return fonts


def render(markup, ink):
    import weasyprint
    from fontTools.ttLib import TTFont
    from weasyprint.urls import FatalURLFetchingError, URLFetcher, URLFetcherResponse

    if weasyprint.__version__ != RENDERER_VERSION:
        raise PdfRenderError('RENDERER_MISMATCH')
    assets = approved_fonts()
    text = DocumentText()
    text.feed(markup)
    for name, required in (('DejaVuSans.ttf', text.characters), ('DejaVuSansMono.ttf', text.code_characters)):
        data, _ = assets[ASSET_ORIGIN + '/fonts/' + name]
        with TTFont(io.BytesIO(data), lazy=True) as font:
            cmap = set(font.getBestCmap())
            if any(not {ord(part) for part in normalize('NFD', chr(codepoint))} <= cmap
                   for codepoint in required - cmap):
                raise PdfRenderError('UNSUPPORTED_GLYPH')
    if ink:
        assets[INK_URL] = (ink, 'image/png')

    class ArchiveFetcher(URLFetcher):
        def fetch(self, url, headers=None):
            if url not in assets:
                raise FatalURLFetchingError('Unapproved archive asset')
            data, content_type = assets[url]
            return URLFetcherResponse(url, body=io.BytesIO(data), headers={'Content-Type': content_type})

    try:
        document = weasyprint.HTML(string=markup, url_fetcher=ArchiveFetcher(fail_on_errors=True)).render()
        if not 0 < len(document.pages) <= MAX_PAGES:
            raise PdfRenderError('PAGE_LIMIT')
        pdf = document.write_pdf()
    except FatalURLFetchingError as error:
        raise PdfRenderError('ASSET_DENIED') from error
    if len(pdf) > MAX_PDF_BYTES:
        raise PdfRenderError('PDF_LIMIT')
    return len(document.pages), pdf


def main():
    logging.disable(logging.CRITICAL)
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_AS, (640 * 1024 * 1024,) * 2)
    resource.setrlimit(resource.RLIMIT_CPU, (15, 18))
    resource.setrlimit(resource.RLIMIT_NOFILE, (128, 128))
    try:
        deny_network()
        stream = sys.stdin.buffer
        size, = struct.unpack('!I', stream.read(4))
        if size > MAX_HTML_BYTES:
            raise PdfRenderError('SOURCE_LIMIT')
        markup = stream.read(size).decode('utf-8')
        ink = stream.read(MAX_INK_BYTES + 1)
        if len(ink) > MAX_INK_BYTES:
            raise PdfRenderError('SOURCE_LIMIT')
        pages, pdf = render(markup, ink)
        sys.stdout.buffer.write(struct.pack('!I', pages) + pdf)
    except PdfRenderError as error:
        sys.stderr.write(error.code)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
