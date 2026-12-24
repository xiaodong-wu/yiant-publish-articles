import runpy
import unittest
from pathlib import Path


check = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "article_structure.py"))["article_structure_error"]
OPEN = '<article class="article-content"><div class="article-table-wrap">'
TABLE = '<table><thead><tr><th>Energy</th></tr></thead><tbody><tr><td>10.20 kWh</td></tr>'
END = '</tbody></table></div>'
AFTER = '<p>Explanation</p><h2>FAQ</h2></article>'


class ArticleStructureTests(unittest.TestCase):
    def test_draft_and_live_parsers_use_the_same_body_boundary(self):
        scripts = Path(__file__).resolve().parents[1] / "scripts"
        for file, name in (("validate_article", "ArticleParser"), ("verify_article", "TextExtractor")):
            parser_class = runpy.run_path(str(scripts / (file + ".py")))[name]
            for inside in ("", "<NAV CLASS=article-toc></NAV>"):
                with self.subTest(parser=name, inside=inside):
                    parser = parser_class()
                    parser.feed(
                        '<article><nav class="article-toc"><a href="#host">Menu</a></nav>'
                        '<article class="copy article-content main">'
                        '<!-- <nav class="article-toc"></nav> -->'
                        '<script>let example = "<nav class=article-toc>"</script>'
                        '<nav data-class="article-toc" class="article-toc-extra"></nav>'
                        '<article>Nested</article>' + inside + '<a href="#body">Body</a>'
                        '</article><nav class="article-toc"></nav></article>'
                    )
                    parser.close()
                    self.assertEqual(parser.article_wrapper_count, 1)
                    self.assertEqual(parser.article_toc_count, int(bool(inside)))
                    self.assertEqual(parser.ignored_template_toc_count, 2)
                    if name == "ArticleParser":
                        self.assertEqual(parser.links, [("#body", "Body")])

    def test_source_and_host_wrapped_tables(self):
        for html in (
            OPEN + TABLE + END + AFTER,
            OPEN + '<div style="overflow:auto">' + TABLE + END + '</div>' + AFTER,
            OPEN + '<table><tr><td><p>Cell<br>line</p></td></tr></table></div>' + AFTER,
            OPEN + TABLE + END + '<div class="article-table-wrap">' + TABLE + END + AFTER,
        ):
            with self.subTest(html=html):
                self.assertEqual(check('<header><div></header>' + html + '<footer><table>'), "")

    def test_reject_incomplete_crossed_or_late_closing_tags(self):
        for html in (
            OPEN + TABLE + AFTER,
            OPEN + TABLE + '</table></div>' + AFTER,
            OPEN + TABLE + '</tbody></table>' + AFTER,
            OPEN + TABLE + '</tbody></div></table>' + AFTER,
            OPEN + TABLE + '<p>Explanation</p>' + END + AFTER,
            OPEN + TABLE + 'absent cell' + END + AFTER,
            OPEN + TABLE + END,
            OPEN + '<table/></div>' + AFTER,
            OPEN + TABLE + END + '</div>' + AFTER,
        ):
            with self.subTest(html=html):
                self.assertIn("Article structure", check(html))
