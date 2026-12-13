"""Character compatibility linter preventing mojibake in legacy database collations."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from contentops_publisher.config import load_yaml_config


@dataclass(frozen=True)
class LintViolation:
    field: str
    symbol: str
    suggestion: str
    snippet: str


class CMSCharacterLinter:
    SUPERSCRIPT_SUBSCRIPT_RE = re.compile(r"[⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎]")
    GREEK_RE = re.compile(r"[\u0370-\u03FF]")

    def __init__(self, root: Path | None = None) -> None:
        rules = load_yaml_config("config/cms_char_rules.yaml", root=root)
        self.forbidden_symbols: list[dict[str, str]] = rules.get("forbidden_symbols", [])
        self.whitelist_patterns: list[re.Pattern[str]] = [
            re.compile(p) for p in rules.get("product_code_whitelist_patterns", [])
        ]

    def _mask_whitelisted_codes(self, text: str) -> str:
        masked = text
        for pattern in self.whitelist_patterns:
            masked = pattern.sub(lambda m: " " * len(m.group(0)), masked)
        return masked

    def lint_text(self, text: str, field_name: str) -> list[LintViolation]:
        # Run only against titles and main body paragraphs, never against immutable SEO footers.
        violations: list[LintViolation] = []
        masked = self._mask_whitelisted_codes(text)

        for entry in self.forbidden_symbols:
            sym = entry["symbol"]
            rep = entry["replacement"]
            start = 0
            while True:
                idx = masked.find(sym, start)
                if idx == -1:
                    break
                ctx_start = max(0, idx - 20)
                ctx_end = min(len(text), idx + len(sym) + 20)
                violations.append(
                    LintViolation(
                        field=field_name,
                        symbol=sym,
                        suggestion=rep,
                        snippet=text[ctx_start:ctx_end],
                    )
                )
                start = idx + len(sym)

        for match in self.SUPERSCRIPT_SUBSCRIPT_RE.finditer(masked):
            idx = match.start()
            violations.append(
                LintViolation(
                    field=field_name,
                    symbol=match.group(0),
                    suggestion="spell out unit in plain words",
                    snippet=text[max(0, idx - 20) : min(len(text), idx + 21)],
                )
            )

        for match in self.GREEK_RE.finditer(masked):
            idx = match.start()
            violations.append(
                LintViolation(
                    field=field_name,
                    symbol=match.group(0),
                    suggestion="replace Greek symbol with plain words",
                    snippet=text[max(0, idx - 20) : min(len(text), idx + 21)],
                )
            )

        return violations

    def lint_article_fields(self, title: str, body_paragraphs: list[str]) -> list[LintViolation]:
        results = self.lint_text(title, "title")
        for idx, para in enumerate(body_paragraphs, start=1):
            results.extend(self.lint_text(para, f"body_paragraph_{idx}"))
        return results
