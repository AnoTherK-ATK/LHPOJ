"""Exercise A00-02 on Ubuntu with synthetic source and an in-memory test CA."""

import argparse
import hashlib
import html
import io
import json
import resource
import statistics
import subprocess
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from importlib.metadata import version
from pathlib import Path

from asn1crypto import keys
from asn1crypto import x509 as asn1_x509
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
from pyhanko.pdf_utils.reader import PdfFileReader
from pyhanko.sign import signers
from pyhanko.sign.fields import SigSeedSubFilter
from pyhanko.sign.validation import SignatureCoverageLevel, validate_pdf_signature
from pyhanko_certvalidator import ValidationContext
from pyhanko_certvalidator.registry import SimpleCertificateStore
from weasyprint import HTML
from weasyprint.urls import FatalURLFetchingError, URLFetcher


STYLE = """
@page {
    size: A4; margin: 16mm 15mm 17mm;
    @bottom-right { content: "Trang " counter(page) " / " counter(pages); }
}
body { font-family: "DejaVu Sans", sans-serif; margin: 0; }
section + section { break-before: page; }
h1 { font-size: 15pt; }
p { font-size: 9pt; overflow-wrap: anywhere; }
.line { display: flex; break-inside: avoid; min-height: 1.35em; font: 9pt "DejaVu Sans Mono", monospace; }
.line span { flex: 0 0 5ch; color: #444; }
.line code { font: inherit; min-width: 0; white-space: pre-wrap; overflow-wrap: anywhere; tab-size: 4; }
"""


class NoAssetFetcher(URLFetcher):
    def __init__(self):
        super().__init__(fail_on_errors=True)
        self.denied = []

    def fetch(self, url, headers=None):
        self.denied.append(url)
        raise ValueError('The archive spike does not load URL resources')


def source_fixture(number):
    vietnamese = 'Chú thích tiếng Việt có đủ ký tự: ă, â, đ, ê, ô, ơ, ư (sắc, huyền, hỏi, ngã, nặng).'
    return '\n'.join([
        f'LHPOJ_START_{number:02d}',
        f'// {vietnamese}',
        '// ' + unicodedata.normalize('NFD', vietnamese),
        '\t<tag attr="double">Literal <tag> & "quotes"</tag>',
        '',
        '// ' + 'Wrap this long source line inside the A4 content area. ' * 5 + f'LHPOJ_LONG_END_{number:02d}',
        *(f'// Synthetic source line {line:03d}' for line in range(1, 130)),
        f'LHPOJ_END_{number:02d}',
        '',
    ]).encode('utf-8')


def render_sources(count, fetcher):
    sections = []
    pins = []
    for number in range(1, count + 1):
        source = source_fixture(number)
        digest = hashlib.sha256(source).hexdigest()
        pins.append(digest)
        rows = [
            f'<div class="line"><span>{line_number}</span><code>{html.escape(line)}</code></div>'
            for line_number, line in enumerate(source.decode('utf-8').split('\n'), 1)
        ]
        heading = f'<section><h1>Bài {number:02d} · #{100 + number}</h1><p>SHA-256 {digest}</p>'
        sections.append(heading + ''.join(rows) + '</section>')
    header = '<!doctype html><html lang="vi"><meta charset="utf-8"><style>' + STYLE + '</style>'
    rendered = HTML(string=header + ''.join(sections) + '</html>', url_fetcher=fetcher).write_pdf()
    return rendered, pins


def certificate(name, key, now, *, issuer=None, issuer_key=None):
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    is_ca = issuer is None
    issuer_name = subject if is_ca else issuer.subject
    return (
        x509.CertificateBuilder().subject_name(subject).issuer_name(issuer_name).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(hours=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=is_ca, path_length=0 if is_ca else None), critical=True)
        .add_extension(x509.KeyUsage(
            digital_signature=not is_ca, content_commitment=not is_ca, key_encipherment=False,
            data_encipherment=False, key_agreement=False, key_cert_sign=is_ca, crl_sign=is_ca,
            encipher_only=False, decipher_only=False,
        ), critical=True)
        .sign(issuer_key or key, hashes.SHA256())
    )


def exercise_signer(unsigned):
    now = datetime.now(timezone.utc)
    root_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    signing_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    root = certificate('LHPOJ Spike Test CA', root_key, now)
    leaf = certificate('LHPOJ Spike Test Signer', signing_key, now, issuer=root, issuer_key=root_key)
    asn1_root = asn1_x509.Certificate.load(root.public_bytes(serialization.Encoding.DER))
    signer = signers.SimpleSigner(
        signing_cert=asn1_x509.Certificate.load(leaf.public_bytes(serialization.Encoding.DER)),
        signing_key=keys.PrivateKeyInfo.load(signing_key.private_bytes(
            serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
        )),
        cert_registry=SimpleCertificateStore(),
    )
    out = io.BytesIO()
    signers.PdfSigner(signers.PdfSignatureMetadata(field_name='ArchiveSpike', subfilter=SigSeedSubFilter.PADES),
                      signer).sign_pdf(IncrementalPdfFileWriter(io.BytesIO(unsigned)), output=out)
    signed = out.getvalue()

    def status(data, roots):
        reader = PdfFileReader(io.BytesIO(data))
        sig, = reader.embedded_signatures
        return validate_pdf_signature(sig, ValidationContext(trust_roots=roots, allow_fetching=False))

    good = status(signed, [asn1_root])
    assert good.intact and good.valid and good.trusted and good.coverage == SignatureCoverageLevel.ENTIRE_FILE
    assert not PdfFileReader(io.BytesIO(unsigned)).embedded_signatures
    assert not status(signed, []).trusted
    changed = signed.replace(b'%PDF-1.7', b'%PDF-1.6', 1)
    assert changed != signed and not status(changed, [asn1_root]).intact
    return signed


def check_rendered(path, count):
    info = subprocess.check_output(['pdfinfo', str(path)], text=True)
    fonts = subprocess.check_output(['pdffonts', str(path)], text=True)
    text = unicodedata.normalize('NFC', subprocess.check_output(['pdftotext', '-layout', str(path), '-'], text=True))
    assert '(A4)' in info and 'DejaVu-Sans-Mono' in fonts
    assert all(line.split()[-5:-2] == ['yes', 'yes', 'yes'] for line in fonts.splitlines()[2:])
    assert 'Chú thích tiếng Việt' in text and 'Literal <tag> & "quotes"' in text
    markers = [
        text.index(f'LHPOJ_{label}_{number:02d}')
        for number in range(1, count + 1) for label in ('START', 'LONG_END', 'END')
    ]
    assert markers == sorted(set(markers))
    pages = next(int(line.split()[-1]) for line in info.splitlines() if line.startswith('Pages:'))
    assert f'Trang 1 / {pages}' in text and f'Trang {pages} / {pages}' in text
    return pages


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path, help='Empty output directory for synthetic PDFs and report')
    args = parser.parse_args()
    args.output.mkdir()
    fetcher = NoAssetFetcher()

    report = {'renderer': version('weasyprint'), 'signer': version('pyHanko'), 'runs': {}}
    for count in (1, 6):
        elapsed = []
        for _ in range(3):
            before = time.perf_counter()
            rendered, pins = render_sources(count, fetcher)
            elapsed.append(round(time.perf_counter() - before, 3))
        path = args.output / f'{count}-sources.pdf'
        path.write_bytes(rendered)
        report['runs'][count] = {
            'seconds': elapsed, 'median_seconds': statistics.median(elapsed),
            'pages': check_rendered(path, count), 'pdf_bytes': len(rendered), 'source_sha256': pins,
        }
    assert not fetcher.denied
    blocked = ['https://example.invalid/archive-spike', 'file:///nonexistent-archive-spike']
    for url in blocked:
        try:
            HTML(string=f'<img src="{url}">', url_fetcher=fetcher).write_pdf()
        except FatalURLFetchingError:
            pass
        else:
            raise AssertionError('A reference outside the local asset policy did not stop rendering')
    assert fetcher.denied == blocked
    (args.output / 'signed.pdf').write_bytes(exercise_signer(rendered))
    report['peak_rss_kib'] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    report['signature_checks'] = ['trusted full-document CMS', 'reject unsigned', 'reject unknown trust root',
                                  'reject modified bytes']
    report['url_checks'] = ['deny network URL', 'deny file URL']
    result = json.dumps(report, indent=2)
    (args.output / 'report.json').write_text(result + '\n', encoding='utf-8')
    print(result)


if __name__ == '__main__':
    main()
