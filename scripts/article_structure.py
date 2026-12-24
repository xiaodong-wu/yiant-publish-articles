"""Track the article boundary and check original markup before browser repairs."""

from html.parser import HTMLParser


class ArticleScopeParser(HTMLParser):
    """Count TOCs by their position relative to the submitted article body."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.article_wrapper_count = 0
        self.article_toc_count = 0
        self.ignored_template_toc_count = 0
        self._article_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag not in {"article", "nav"}:
            return
        classes = (dict(attrs).get("class") or "").split()
        if tag == "article":
            body = "article-content" in classes
            if body:
                self.article_wrapper_count += 1
            # A nested <article> without the body class also has an end tag.
            if body or self._article_depth:
                self._article_depth += 1
        elif "article-toc" in classes:
            if self._article_depth:
                self.article_toc_count += 1
            else:
                self.ignored_template_toc_count += 1

    def handle_endtag(self, tag):
        if tag == "article" and self._article_depth:
            self._article_depth -= 1


# Browsers move illegal content before a table ("foster parenting"). A DOM
# reconstructed by a browser or BeautifulSoup can therefore look balanced.
_TABLE_CHILDREN = {
    "table": {"caption", "colgroup", "col", "thead", "tbody", "tfoot", "tr"},
    "thead": {"tr"},
    "tbody": {"tr"},
    "tfoot": {"tr"},
    "tr": {"th", "td"},
    "colgroup": {"col"},
}
_TRACKED = set(_TABLE_CHILDREN) | {"caption", "td", "th", "div", "article"}


class _StructureParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack = []
        self.error = ""

    def fail(self, message):
        line, column = self.getpos()
        self.error = f"Article structure at {line}:{column + 1}: {message}"

    def handle_starttag(self, tag, attrs):
        if self.error:
            return
        classes = (dict(attrs).get("class") or "").split()
        if not self.stack:
            if tag == "article" and "article-content" in classes:
                self.stack.append((tag, False))
            return

        parent = self.stack[-1][0]
        if parent in _TABLE_CHILDREN and tag not in _TABLE_CHILDREN[parent]:
            self.fail(f"unexpected <{tag}> inside <{parent}>. Check closing table tags.")
            return
        if tag in {"p", "h2", "h3", "figure", "section", "ul", "ol", "blockquote"}:
            in_wrap = any(wrap for _, wrap in self.stack)
            if in_wrap and not any(t in {"td", "th", "caption"} for t, _ in self.stack):
                self.fail(f"close .article-table-wrap before <{tag}>")
                return
        if tag in _TRACKED:
            self.stack.append((tag, tag == "div" and "article-table-wrap" in classes))

    def handle_startendtag(self, tag, attrs):
        if self.stack and not self.error and tag in _TRACKED:
            self.fail(f"<{tag}> requires an explicit closing tag")
        else:
            super().handle_startendtag(tag, attrs)

    def handle_data(self, data):
        if not self.error and self.stack and data.strip():
            tag = self.stack[-1][0]
            if tag in _TABLE_CHILDREN:
                self.fail(f"unexpected text inside <{tag}>. Check closing table tags.")

    def handle_endtag(self, tag):
        if self.error or not self.stack or tag not in _TRACKED:
            return
        expected, _ = self.stack[-1]
        if expected != tag:
            self.fail(f"expected </{expected}> before </{tag}>")
            return
        self.stack.pop()


def article_structure_error(markup: str) -> str:
    """Return the first structural fault, restricted to the article on a live page."""
    parser = _StructureParser()
    parser.feed(markup)
    parser.close()
    if parser.stack and not parser.error:
        parser.fail(f"unclosed <{parser.stack[-1][0]}> at end of input")
    return parser.error
