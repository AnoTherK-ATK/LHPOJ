"""Reproducible preparation of the single invisible archive signature field."""

from hashlib import sha256
from io import BytesIO

from pyhanko.pdf_utils import generic
from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
from pyhanko.pdf_utils.reader import PdfFileReader
from pyhanko.sign.fields import SigFieldSpec, append_signature_field
from signing_contract import FIELD_NAME, SigningError


class PreparationWriter(IncrementalPdfFileWriter):
    @classmethod
    def _handle_id(cls, previous):
        # pyHanko 0.38.2 normally randomises the second identifier on every write.
        source = previous.stream
        position = source.tell()
        try:
            source.seek(0)
            digest = sha256(source.read()).digest()
        finally:
            source.seek(position)
        try:
            first, _ = previous.trailer['/ID']
            if isinstance(first, generic.TextStringObject):
                first = generic.ByteStringObject(first.original_bytes)
        except KeyError:
            first = generic.ByteStringObject(digest[:16])
        return generic.ArrayObject([first, generic.ByteStringObject(digest[16:])])

    def _update_meta(self):
        # Preserve the base Info and XMP exactly when adding the empty field.
        pass


def prepare_pdf(unsigned):
    source = BytesIO(unsigned)
    reader = PdfFileReader(source, strict=True)
    if (reader.security_handler is not None or reader.input_version < (1, 7) or
            reader.embedded_signatures or '/AcroForm' in reader.root):
        raise SigningError('INVALID_UNSIGNED_PDF')
    writer = PreparationWriter(source, prev=reader)
    append_signature_field(writer, SigFieldSpec(sig_field_name=FIELD_NAME, on_page=0, box=(0, 0, 0, 0)))
    writer.root['/AcroForm'][generic.pdf_name('/SigFlags')] = generic.NumberObject(3)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()
