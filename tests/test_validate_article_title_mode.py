from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


validate_article = load_module(
    "validate_article_title_mode",
    ROOT / "scripts" / "validate_article.py",
)
select_title_mode = load_module(
    "select_title_mode",
    ROOT / "scripts" / "select_title_mode.py",
)


KEYWORD = "thermal paper manufacturers"


def seed_for_mode(mode: str) -> str:
    for index in range(1000):
        seed = f"run-1|example.com|{index}|{KEYWORD}"
        roll = validate_article.stable_percentage_roll(seed)
        if (roll < 70) == (mode == "question"):
            return seed
    raise AssertionError(f"Unable to find a deterministic {mode} seed")


class TitleModeTests(unittest.TestCase):
    def test_selector_and_validator_use_the_same_roll(self) -> None:
        for mode in ("question", "statement"):
            seed = seed_for_mode(mode)
            selected = select_title_mode.select_title_mode(seed)

            self.assertEqual(
                selected["roll"],
                validate_article.stable_percentage_roll(seed),
            )
            self.assertEqual(selected["title_mode"], mode)

    def test_question_roll_requires_a_natural_question_title(self) -> None:
        seed = seed_for_mode("question")
        title = "How Do Thermal Paper Manufacturers Verify Roll Consistency?"

        result = validate_article.validate_title_mode(title, KEYWORD, seed)

        self.assertEqual(result[1], "question")
        self.assertTrue(result[2])
        self.assertEqual(result[3], [])

    def test_statement_roll_rejects_a_question_title(self) -> None:
        seed = seed_for_mode("statement")
        title = "How Do Thermal Paper Manufacturers Verify Roll Consistency?"

        errors = validate_article.validate_title_mode(title, KEYWORD, seed)[3]

        self.assertTrue(any("requires a non-question title" in error for error in errors))

    def test_keyword_colon_prefix_is_rejected(self) -> None:
        seed = seed_for_mode("question")
        title = "Thermal Paper Manufacturers: How Is Roll Consistency Verified?"

        errors = validate_article.validate_title_mode(title, KEYWORD, seed)[3]

        self.assertTrue(any("colon or dash prefix" in error for error in errors))


class AudienceTests(unittest.TestCase):
    def test_market_names_demonyms_and_codes(self) -> None:
        for market, terms in (
            ("以色列", ("Israel", "Israeli", "IL")),
            ("乌克兰", ("Ukraine", "Ukrainian", "UA")),
            ("土耳其", ("Turkey", "Türkiye", "TÜRKİYE", "Turkish", "TR")),
            ("也门", ("Yemen", "Yemeni", "YE")),
            ("东南亚", ("Southeast Asia", "South-East Asian", "SEA")),
            ("越南", ("Vietnam", "Vietnamese", "VN")),
            ("俄罗斯", ("Russia", "Russian", "RU")),
            ("Germany", ("German",)),
        ):
            for term in terms:
                with self.subTest(market=market, term=term):
                    matches, errors = validate_article.validate_title_audience_context(
                        f"Battery Connectors For {term} Projects", "battery connectors",
                        f"法国、{market}", "",
                    )
                    self.assertTrue(matches)
                    self.assertTrue(errors)

    def test_customer_roles_in_compound_chinese_labels(self) -> None:
        for customer, terms in (
            ("电池组装厂采购", ("Assemblers", "Assembly Plants", "Buyers", "Procurement")),
            ("项目负责人", ("Project Lead", "Project Managers", "Project Owners")),
            ("进出口经销商", ("Importers", "Exporters", "Distributors", "Dealers")),
        ):
            for term in terms:
                with self.subTest(customer=customer, term=term):
                    matches, errors = validate_article.validate_title_audience_context(
                        f"How {term} Select Cable Connectors", "cable connectors", "", customer,
                    )
                    self.assertIn(term.lower(), matches)
                    self.assertTrue(errors)

    def test_technical_terms_and_model_codes_are_not_audience_labels(self) -> None:
        result = validate_article.validate_title_audience_context(
            "How EV Cable Assembly Affects Current Distribution In TR-100 Sea Freight Units",
            "cable assembly", "东南亚、土耳其、俄罗斯、越南", "EV组装厂、经销商",
        )
        self.assertEqual(result, ([], []))

    def test_only_the_exact_keyword_is_exempt(self) -> None:
        keyword = "battery pack assemblers"
        title = "How Battery Pack Assemblers Choose Connectors"
        self.assertEqual(
            validate_article.validate_title_audience_context(title, keyword, "", "组装厂"),
            ([], []),
        )
        matches, _ = validate_article.validate_title_audience_context(
            title + " For Assembly Plants", keyword, "", "组装厂",
        )
        self.assertEqual(matches, ["assembly plants"])

    def test_inline_cta_cannot_reintroduce_translated_audience(self) -> None:
        content = (
            '<article class="article-content"><p data-article-cta="inline">'
            "Vietnamese project managers can share a connector drawing to confirm "
            "the pin dimensions before sample approval.</p></article>"
        )
        parser = validate_article.ArticleParser()
        parser.feed(content)
        parser.close()
        _, matches, errors = validate_article.validate_article_ending(
            parser, content, "越南", "项目负责人", "product-selection", "evaluation", "inline-cta",
        )
        self.assertEqual(matches, ["project managers", "vietnamese"])
        self.assertTrue(any("CTA must not label" in error for error in errors))


if __name__ == "__main__":
    unittest.main()
