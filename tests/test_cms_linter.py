from contentops_publisher.validation.cms_linter import CMSCharacterLinter


def test_detects_forbidden_symbols_and_unicode_ranges():
    linter = CMSCharacterLinter()
    issues = linter.lint_article_fields(
        "Batching output 60 m³ at 25°C",
        ["Flow rate ±15% with α sensor and H₂O line."],
    )
    symbols = {i.symbol for i in issues}
    assert "m³" in symbols
    assert "°C" in symbols
    assert "±" in symbols
    assert "%" in symbols
    assert "α" in symbols
    assert "₂" in symbols


def test_allows_whitelisted_product_codes_and_clean_text():
    linter = CMSCharacterLinter()
    issues = linter.lint_article_fields(
        "Field maintenance for MOD-1500/1000 and SKU-2048",
        ["Certified under ISO-9001 and SERIES-HX-400 across 60 cubic meters per hour."],
    )
    assert issues == []
