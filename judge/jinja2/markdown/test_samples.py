from django.test import SimpleTestCase

from . import fragments_to_tree, markdown


SAMPLE = '```sample\n[input]\n2\n[case 1]\n2\nBB\n[case 2]\n3\nRBR\n[output]\n[case 1]\n2\n[case 2]\n1\n```'


class SampleCasesTest(SimpleTestCase):
    def test_pairs_and_exact_copy_text_survive_sanitizer(self):
        for style in ('problem', 'solution', 'default'):
            with self.subTest(style=style):
                tree = fragments_to_tree(markdown(SAMPLE, style))
                self.assertEqual(len(tree.xpath('.//span[contains(@class,"sample-case-1 ")]')), 2)
                self.assertEqual(len(tree.xpath('.//span[contains(@class,"sample-case-2 ")]')), 2)
                self.assertEqual([node.text_content() for node in tree.xpath('.//pre/code')],
                                 ['2\n2\nBB\n3\nRBR\n', '2\n1\n'])

    def test_sample_data_is_literal_and_safe(self):
        source = SAMPLE.replace('BB', '<script>alert(1)</script> ~s_i~ $x$ **b** &')
        tree = fragments_to_tree(markdown(source, 'problem'))
        self.assertFalse(tree.xpath('.//script | .//math | .//strong[not(@class)]'))
        self.assertIn('<script>alert(1)</script> ~s_i~ $x$ **b** &', tree.text_content())

    def test_invalid_pairs_fall_back_to_code(self):
        for source in (SAMPLE.replace('[case 2]', '[case 3]', 1),
                       SAMPLE.replace('[output]', '[input]'),
                       SAMPLE.replace('[case 2]\n1', '1')):
            tree = fragments_to_tree(markdown(source, 'problem'))
            self.assertFalse(tree.xpath('.//div[@class="sample-cases"]'))
            self.assertIn('[input]', tree.text_content())

    def test_example_inside_documentation_fence_is_not_parsed(self):
        tree = fragments_to_tree(markdown('````markdown\n' + SAMPLE + '\n````', 'problem'))
        self.assertFalse(tree.xpath('.//div[@class="sample-cases"]'))
