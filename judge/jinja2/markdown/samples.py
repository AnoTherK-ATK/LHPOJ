import re
from html import escape

import markdown2
from django.utils.translation import gettext as _


def render_sample(source):
    """Parse explicit case boundaries; never guess from sample values."""
    panels = {}
    side = None
    case = None
    for line in source.splitlines():
        if line in ('[input]', '[output]'):
            side = line[1:-1]
            if side in panels:
                return None
            panels[side] = {0: []}
            case = 0
        elif re.fullmatch(r'\[case [1-9][0-9]*\]', line):
            if side is None:
                return None
            case = int(line[6:-1])
            if case != len(panels[side]):
                return None
            panels[side][case] = []
        elif side is not None:
            panels[side][case].append(line)
        elif line.strip():
            return None
    if set(panels) != {'input', 'output'}:
        return None
    if list(panels['input']) != list(panels['output']) or len(panels['input']) < 2:
        return None
    parts = ['<div class="sample-cases">']
    for side, label in (('input', _('Input')), ('output', _('Output'))):
        parts.append('<div class="sample-panel"><div class="sample-io-header">'
                     '<strong class="sample-panel-title">%s</strong></div><pre><code>' % escape(label))
        for number, lines in panels[side].items():
            if not lines:
                if number:
                    return None
                continue
            cls = 'sample-prefix' if not number else 'sample-case sample-case-%d sample-case-%s' % (
                number, 'even' if number % 2 == 0 else 'odd',
            )
            parts.append('<span class="%s">%s</span>' % (cls, escape('\n'.join(lines) + '\n')))
        parts.append('</code></pre></div>')
    parts.append('</div>')
    return ''.join(parts)


class SampleCases(markdown2.Extra):
    name = 'sample-cases'
    order = ((markdown2.FencedCodeBlocks,), ())

    def run(self, text):
        def replace(match):
            if match.group(2) != 'sample':
                return match.group(0)
            rendered = render_sample(match.group(3))
            if rendered is None:
                return match.group(0)
            return self.md._hash_html_block_sub(rendered)
        return markdown2.FencedCodeBlocks.fenced_code_block_re.sub(replace, text)


SampleCases.register()
