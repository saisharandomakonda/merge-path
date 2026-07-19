from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML_DIR = ROOT / "build_docs" / "html"
PAGES = ("index.html", "architecture.html", "milestones.html", "data-model.html")


class _DocumentParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.ids: set[str] = set()
        self.links: list[str] = []
        self.has_main = False
        self.has_h1 = False
        self.has_viewport = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if identifier := values.get("id"):
            self.ids.add(identifier)
        if tag == "a" and (href := values.get("href")):
            self.links.append(href)
        if tag == "main":
            self.has_main = True
        if tag == "h1":
            self.has_h1 = True
        if tag == "meta" and values.get("name") == "viewport":
            self.has_viewport = True


def _parse(filename: str) -> tuple[str, _DocumentParser]:
    text = (HTML_DIR / filename).read_text(encoding="utf-8")
    parser = _DocumentParser()
    parser.feed(text)
    return text, parser


def test_architecture_html_pack_is_complete_and_self_contained() -> None:
    for filename in PAGES:
        path = HTML_DIR / filename
        assert path.is_file(), filename
        text, parser = _parse(filename)
        assert text.lower().startswith("<!doctype html>")
        assert parser.has_main
        assert parser.has_h1
        assert parser.has_viewport
        assert "<style>" in text
        assert "prefers-reduced-motion" in text
        assert "https://" not in text
        assert "http://" not in text


def test_navigation_and_source_links_resolve() -> None:
    for filename in PAGES:
        _, parser = _parse(filename)
        for href in parser.links:
            if href.startswith("#"):
                assert href[1:] in parser.ids
                continue
            target = (HTML_DIR / href.split("#", 1)[0]).resolve()
            assert target.exists(), f"{filename}: missing {href}"


def test_visual_pack_contains_required_architecture_concepts() -> None:
    combined = "\n".join(_parse(filename)[0].lower() for filename in PAGES)
    for concept in (
        "immutable evidence",
        "independent self-review",
        "public action gateway",
        "historical replay",
        "shadow",
        "human approval",
        "automatic rollback",
        "silent skip",
        "idempotency",
    ):
        assert concept in combined
