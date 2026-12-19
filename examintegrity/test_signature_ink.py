from django.test import SimpleTestCase

from examintegrity.signature_ink import validate_signature_strokes


class SignatureInkTest(SimpleTestCase):
    def test_rejects_invalid_dimensions_coordinates_and_non_strokes(self):
        initial = {'width': 640, 'height': 240, 'paths': [[{'x': 0, 'y': 1}, {'x': 2, 'y': 3}]]}
        invalid = (
            dict(initial, width=True),
            dict(initial, height=4001),
            dict(initial, paths=[[]]),
            dict(initial, paths=[[{'x': 0, 'y': 0}]]),
            dict(initial, paths=[[{'x': False, 'y': 1}]]),
            dict(initial, paths=[[{'x': 10 ** 309, 'y': 1}]]),
            dict(initial, paths=[[{'x': -1, 'y': 0}]]),
            dict(initial, paths=[[{'x': float('nan'), 'y': 1}]]),
            dict(initial, paths=[[{'x': 0, 'y': float('inf')}]]),
            dict(initial, paths=[[{'x': 0, 'y': 0, 'pressure': 1}]]),
            dict(initial, svg='<svg/>'),
        )
        for payload in invalid:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                validate_signature_strokes(payload)

    def test_rejects_overall_point_limit_before_deduplication(self):
        with self.assertRaises(ValueError):
            validate_signature_strokes({
                'width': 640, 'height': 240, 'paths': [[{'x': 0, 'y': 1}, {'x': 2, 'y': 3}] * 2001] * 3,
            })
