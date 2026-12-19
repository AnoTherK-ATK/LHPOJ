from hashlib import sha256


class PdfRenderError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


RENDERER_VERSION = '70.0'
MAX_SOURCE_BYTES = 192 * 1024
MAX_SOURCE_LINES = 6000
MAX_LINE_COLUMNS = 3600
MAX_HTML_BYTES = 1024 * 1024
MAX_PDF_BYTES = 4 * 1024 * 1024
MAX_INK_BYTES = 256 * 1024
MAX_PAGES = 96
RENDER_TIMEOUT_SECONDS = 25
ASSET_ORIGIN = 'https://archive.invalid'
INK_URL = ASSET_ORIGIN + '/ink.png'
FONT_SHA256 = {
    'DejaVuSans.ttf': '690243adfefe0ce154b547db6205794bd30ac4277275179517a90994f4980648',
    'DejaVuSansMono.ttf': '39c29931201f08dd89fdba4129c76288e6baeecf7c94fe4f6a757f2b50718b1b',
}
TEMPLATE_SHA256 = {'v1': '2aa955764a0ef97f671ab48c1a375c3e536779d5bce9a65cda9f4492f1750f0a'}


def hash_bytes(data):
    return sha256(data).hexdigest()
