"""Config-driven Playwright RPA adapter for custom and legacy admin CMS panels."""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from playwright.sync_api import BrowserContext, Page, sync_playwright

from contentops_publisher.cms.auth import CMSCredential, load_cms_credentials
from contentops_publisher.cms.base import BaseCMSAdapter, CMSPublishResult, assert_create_only_url
from contentops_publisher.config import now_local
from contentops_publisher.validation.footer_guard import render_article_html

CAPTCHA_MARKERS = ("g-recaptcha", "h-captcha", "cf-turnstile", "captcha", "verify you are human")

DEFAULT_LOGIN_USER_SELECTOR = (
    "input[name='LoginForm[username]'], input[type='email'], "
    "input[name*='email' i], input[name*='user' i], input[type='text']"
)
DEFAULT_LOGIN_PASS_SELECTOR = "input[name='LoginForm[password]'], input[type='password']"
DEFAULT_LOGIN_SUBMIT_SELECTOR = (
    "form#verticalForm button, form button[type='submit'], "
    "button[type='submit'], input[type='submit'], form button"
)
DEFAULT_FORM_SUBMIT_SELECTOR = (
    "button.btn.btn-primary[type='submit'], button[name='yt0'], "
    "form button[type='submit'], input[type='submit']"
)


def _resolve_chromium_executable() -> str | None:
    env_bin = os.environ.get("CONTENTOPS_CHROMIUM_BIN")
    if env_bin:
        return env_bin
    for candidate in ("/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome"):
        if Path(candidate).exists():
            return candidate
    return None


def _detect_captcha(page: Page) -> bool:
    html_lower = page.content().lower()
    return any(marker in html_lower for marker in CAPTCHA_MARKERS)


def _goto_with_retry(page: Page, url: str, timeout: int = 90000) -> None:
    for attempt in range(3):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=timeout)
            return
        except Exception:
            if attempt == 2:
                raise
            page.wait_for_timeout(5000)


def _set_rich_editor_html(page: Page, selector: str, html_content: str) -> None:
    # Detect TinyMCE, CKEditor 4/5, Summernote, Redactor, contenteditable, or plain textarea.
    res = page.evaluate(
        """({selector, html}) => {
            const el = document.querySelector(selector);
            if (!el) return {ok: false, reason: 'missing_element'};
            const elId = el.id || '';

            if (window.tinymce && elId && window.tinymce.get(elId)) {
                window.tinymce.get(elId).setContent(html);
                el.value = html;
                el.dispatchEvent(new Event('change', {bubbles: true}));
                return {ok: true, mode: 'tinymce'};
            }
            if (window.CKEDITOR && window.CKEDITOR.instances && elId && window.CKEDITOR.instances[elId]) {
                window.CKEDITOR.instances[elId].setData(html);
                return {ok: true, mode: 'ckeditor4'};
            }
            const ck5Host = el.closest('.ck-editor') || (el.parentElement && el.parentElement.querySelector('.ck-editor__editable'));
            const ck5Editable = ck5Host && (ck5Host.ckeditorInstance ? ck5Host : ck5Host.querySelector && ck5Host.querySelector('.ck-editor__editable'));
            if (ck5Editable && ck5Editable.ckeditorInstance) {
                ck5Editable.ckeditorInstance.setData(html);
                return {ok: true, mode: 'ckeditor5'};
            }

            if (window.jQuery && (el.classList.contains('summernote') || (el.nextElementSibling && el.nextElementSibling.classList.contains('note-editor')))) {
                const $el = window.jQuery(el);
                if (typeof $el.summernote === 'function') {
                    $el.summernote('code', html);
                    el.value = html;
                    $el.trigger('change');
                    return {ok: true, mode: 'summernote'};
                }
            }

            if (el.isContentEditable) {
                el.innerHTML = html;
                el.dispatchEvent(new Event('input', {bubbles: true}));
                return {ok: true, mode: 'contenteditable'};
            }

            el.value = html;
            const box = el.closest('.redactor_box, .redactor-box, .ql-container, .control-group, .form-group') || el.parentElement;
            const editable = box ? box.querySelector('.redactor_editor, .redactor-editor, .ql-editor, [contenteditable="true"]') : null;
            if (editable) {
                editable.innerHTML = html;
            }
            if (window.jQuery) {
                const $el = window.jQuery(el);
                try { $el.redactor('set', html); } catch (_) {}
                try { $el.redactor('code.set', html); } catch (_) {}
                $el.trigger('change');
            }
            el.dispatchEvent(new Event('input', {bubbles: true}));
            el.dispatchEvent(new Event('change', {bubbles: true}));
            return {ok: true, mode: editable ? 'rich_dom' : 'textarea'};
        }""",
        {"selector": selector, "html": html_content},
    )
    if not res.get("ok"):
        raise RuntimeError(f"Failed setting rich editor HTML on '{selector}': {res}")


def _apply_date_fields(page: Page, rpa_cfg: dict[str, Any], dt: datetime) -> None:
    date_cfg = rpa_cfg.get("date_fields") or {"mode": "none"}
    mode = date_cfg.get("mode", "none")
    if mode == "none":
        return

    if mode == "single_input":
        sel = date_cfg["selector"]
        fmt = date_cfg.get("format", "%Y-%m-%d")
        loc = page.locator(sel)
        if loc.count() > 0:
            page.evaluate(
                """({selector, val}) => {
                    const el = document.querySelector(selector);
                    if (el) {
                        el.value = val;
                        el.dispatchEvent(new Event('input', {bubbles: true}));
                        el.dispatchEvent(new Event('change', {bubbles: true}));
                    }
                }""",
                {"selector": sel, "val": dt.strftime(fmt)},
            )
        return

    if mode == "split_selects":
        mapping = {
            date_cfg.get("year_selector", "#Date_year"): str(dt.year),
            date_cfg.get("month_selector", "#Date_month"): str(dt.month),
            date_cfg.get("day_selector", "#Date_date"): str(dt.day),
            date_cfg.get("hour_selector", "#Date_hours"): str(dt.hour),
            date_cfg.get("minute_selector", "#Date_minutes"): str(dt.minute),
            date_cfg.get("second_selector", "#Date_seconds"): str(dt.second),
        }
        for sel, val in mapping.items():
            if not sel:
                continue
            loc = page.locator(sel)
            if loc.count() > 0:
                try:
                    loc.select_option(val)
                except Exception:
                    loc.select_option(val.zfill(2))


def _switch_language_tab(page: Page, tab_selector: str, target_input_selector: str, delay_ms: int) -> None:
    target = page.locator(target_input_selector)
    target.wait_for(state="attached", timeout=15000)
    if target.is_visible():
        return
    tabs = page.locator(tab_selector)
    count = tabs.count()
    for idx in range(count):
        item = tabs.nth(idx)
        if item.is_visible():
            item.click()
            page.wait_for_timeout(delay_ms)
            if target.is_visible():
                return
    raise RuntimeError(f"Could not reveal '{target_input_selector}' using tab selector '{tab_selector}'")


def _apply_extra_fields(page: Page, actions: list[dict[str, Any]], art: dict[str, Any], delay_ms: int) -> None:
    meta = art.get("cms_fields") or {}
    for item in actions:
        selector = item["selector"]
        action = item.get("action", "fill")
        meta_key = item.get("article_field")
        val = meta.get(meta_key, item.get("value", "")) if meta_key else item.get("value", "")

        if item.get("skip_if_empty") and (val is None or str(val) == ""):
            continue
        loc = page.locator(selector)
        if item.get("optional", False) and loc.count() == 0:
            continue

        if action == "fill":
            page.fill(selector, str(val))
        elif action == "clear":
            page.fill(selector, "")
        elif action == "select":
            try:
                page.select_option(selector, str(val))
            except Exception:
                fallback_label = item.get("fallback_label") or str(val)
                page.select_option(selector, label=fallback_label)
        elif action == "check":
            page.check(selector)
        elif action == "uncheck":
            page.uncheck(selector)
        else:
            raise ValueError(f"Unsupported RPA extra_fields action: {action}")
        page.wait_for_timeout(delay_ms)


def _extract_created_id(page: Page, rpa_cfg: dict[str, Any], lookup_title: str) -> str | None:
    post_url = page.url
    id_regex = rpa_cfg.get("created_id_url_regex", r"(?:[?&]id=(\d+)|/blog/(?:view|update|detail)?/?(\d+)(?:\?|$)|/(\d+)$)")
    m = re.search(id_regex, post_url, flags=re.IGNORECASE)
    if m:
        for grp in m.groups():
            if grp and grp.isdigit():
                return grp

    table_selector = rpa_cfg.get("listing_row_selector", "table tbody tr")
    return page.evaluate(
        """({rowSelector, expectedTitle}) => {
            const needle = expectedTitle.toLowerCase().slice(0, 30);
            const rows = Array.from(document.querySelectorAll(rowSelector));
            for (const row of rows) {
                if (row.innerText.toLowerCase().includes(needle)) {
                    const links = Array.from(row.querySelectorAll('a[href]'));
                    for (const a of links) {
                        const match = a.href.match(/[?&]id=(\\d+)|\\/(\\d+)(?:\\?|$)/);
                        if (match) return match[1] || match[2];
                    }
                    const firstTd = row.querySelector('td');
                    if (firstTd && /^\\d+$/.test(firstTd.innerText.trim())) {
                        return firstTd.innerText.trim();
                    }
                }
            }
            return null;
        }""",
        {"rowSelector": table_selector, "expectedTitle": lookup_title},
    )


class GenericBrowserRPAAdapter(BaseCMSAdapter):
    adapter_type = "generic_browser_rpa"

    def _login(self, page: Page, cred: CMSCredential, domain: str, rpa_cfg: dict[str, Any], delay_ms: int) -> None:
        assert_create_only_url(cred.admin_login_url, domain)
        _goto_with_retry(page, cred.admin_login_url, timeout=90000)
        page.wait_for_timeout(delay_ms)

        if _detect_captcha(page):
            raise RuntimeError(
                f"CAPTCHA detected on login page {cred.admin_login_url}. Stopping cleanly without bypassing."
            )

        login_cfg = rpa_cfg.get("login") or {}
        user_sel = login_cfg.get("username_selector", DEFAULT_LOGIN_USER_SELECTOR)
        pass_sel = login_cfg.get("password_selector", DEFAULT_LOGIN_PASS_SELECTOR)
        sub_sel = login_cfg.get("submit_selector", DEFAULT_LOGIN_SUBMIT_SELECTOR)

        user_input = page.locator(user_sel).first
        pass_input = page.locator(pass_sel).first

        user_input.click()
        user_input.fill(cred.username_or_email)
        page.wait_for_timeout(delay_ms)

        pass_input.click()
        pass_input.fill(cred.password)
        page.wait_for_timeout(delay_ms)

        submit_btn = page.locator(sub_sel).first
        with page.expect_navigation(wait_until="domcontentloaded", timeout=90000):
            submit_btn.click()
        page.wait_for_timeout(800)

        if _detect_captcha(page):
            raise RuntimeError("CAPTCHA challenge appeared after login submission. Stopping cleanly.")

    def inspect_target(
        self,
        site_key: str,
        site_cfg: dict[str, Any],
        *,
        creds_path: Path | None = None,
    ) -> dict[str, Any]:
        domain = site_cfg["domain"]
        create_url = site_cfg["rpa"]["create_url"]
        cred = load_cms_credentials(site_key, creds_path=creds_path)
        assert_create_only_url(cred.admin_login_url, domain)
        assert_create_only_url(create_url, domain)

        exec_path = _resolve_chromium_executable()
        launch_kwargs: dict[str, Any] = {"headless": True, "args": ["--disable-quic"]}
        if exec_path:
            launch_kwargs["executable_path"] = exec_path

        with sync_playwright() as pw:
            browser = pw.chromium.launch(**launch_kwargs)
            page = browser.new_page()
            try:
                self._login(page, cred, domain, site_cfg.get("rpa") or {}, delay_ms=400)
                _goto_with_retry(page, create_url, timeout=90000)
                page.wait_for_timeout(800)
                fields = page.evaluate(
                    """() => Array.from(document.querySelectorAll('input, textarea, select, button')).map(el => ({
                        tag: el.tagName.toLowerCase(),
                        type: el.getAttribute('type') || '',
                        name: el.getAttribute('name') || '',
                        id: el.id || '',
                        className: el.className || ''
                    }))"""
                )
                return {
                    "site_key": site_key,
                    "adapter_type": self.adapter_type,
                    "create_url": page.url,
                    "captcha_detected": _detect_captcha(page),
                    "field_count": len(fields),
                    "fields": fields,
                }
            finally:
                browser.close()

    def publish_batch(
        self,
        site_key: str,
        site_cfg: dict[str, Any],
        articles: list[dict[str, Any]],
        *,
        defaults_cfg: dict[str, Any] | None = None,
        on_published: Callable[[dict[str, Any], CMSPublishResult], None] | None = None,
        target_date: tuple[int, int, int] | None = None,
        creds_path: Path | None = None,
        project_root: Path | None = None,
    ) -> list[CMSPublishResult]:
        defaults = defaults_cfg or {}
        rpa_cfg = site_cfg["rpa"]
        idle_sec = int(site_cfg.get("post_submit_idle_seconds", defaults.get("post_submit_idle_seconds", 10)))
        delay_ms = int(site_cfg.get("human_action_delay_ms", defaults.get("human_action_delay_ms", 400)))
        domain = site_cfg["domain"]
        create_url = rpa_cfg["create_url"]
        url_template = site_cfg.get("article_url_template")
        footer_keys: dict[str, str] = site_cfg.get("footer_keys") or {}
        langs: list[str] = site_cfg.get("languages", ["en"])
        report_lang: str = site_cfg.get("report_title_language", langs[0])

        cred = load_cms_credentials(site_key, creds_path=creds_path)
        exec_path = _resolve_chromium_executable()
        launch_kwargs: dict[str, Any] = {"headless": True, "args": ["--disable-quic"]}
        if exec_path:
            launch_kwargs["executable_path"] = exec_path

        results: list[CMSPublishResult] = []
        with sync_playwright() as pw:
            browser = pw.chromium.launch(**launch_kwargs)
            context: BrowserContext = browser.new_context()
            page = context.new_page()
            try:
                self._login(page, cred, domain, rpa_cfg, delay_ms=delay_ms)

                for art_idx, art in enumerate(articles):
                    assert_create_only_url(create_url, domain)
                    _goto_with_retry(page, create_url, timeout=90000)
                    page.wait_for_timeout(800)

                    dt_now = now_local()
                    if target_date and (dt_now.year, dt_now.month, dt_now.day) != target_date:
                        y, m, d = target_date
                        dt_now = dt_now.replace(year=y, month=m, day=d, hour=23, minute=55, second=art_idx % 60)
                    _apply_date_fields(page, rpa_cfg, dt_now)
                    page.wait_for_timeout(delay_ms)

                    versions = art["versions"]
                    multilang_cfg = rpa_cfg.get("multilang")
                    if multilang_cfg and multilang_cfg.get("enabled", False):
                        tab_sel = multilang_cfg["tab_selector"]
                        title_tpl = multilang_cfg["title_selector_template"]
                        content_tpl = multilang_cfg["content_selector_template"]
                        for lang in langs:
                            ver = versions[lang]
                            t_sel = title_tpl.format(lang=lang)
                            c_sel = content_tpl.format(lang=lang)
                            _switch_language_tab(page, tab_sel, t_sel, delay_ms=delay_ms)
                            html_body = render_article_html(
                                ver["body_paragraphs"],
                                footer_keys.get(lang),
                                project_root=project_root,
                            )
                            page.fill(t_sel, ver["title"].strip())
                            page.wait_for_timeout(delay_ms)
                            _set_rich_editor_html(page, c_sel, html_body)
                            page.wait_for_timeout(delay_ms)
                    else:
                        primary_lang = langs[0]
                        ver = versions[primary_lang]
                        t_sel = rpa_cfg["title_selector"]
                        c_sel = rpa_cfg["content_selector"]
                        html_body = render_article_html(
                            ver["body_paragraphs"],
                            footer_keys.get(primary_lang),
                            project_root=project_root,
                        )
                        page.fill(t_sel, ver["title"].strip())
                        page.wait_for_timeout(delay_ms)
                        _set_rich_editor_html(page, c_sel, html_body)
                        page.wait_for_timeout(delay_ms)

                    _apply_extra_fields(page, rpa_cfg.get("extra_fields") or [], art, delay_ms=delay_ms)

                    img_sel = rpa_cfg.get("image_input_selector")
                    if img_sel and art.get("image_local_path"):
                        page.set_input_files(img_sel, str(Path(art["image_local_path"]).resolve()))
                        page.wait_for_timeout(delay_ms)

                    status_sel = rpa_cfg.get("status_selector")
                    if status_sel and "status_value" in rpa_cfg:
                        page.select_option(status_sel, str(rpa_cfg["status_value"]))
                        page.wait_for_timeout(delay_ms)

                    sub_sel = rpa_cfg.get("submit_selector", DEFAULT_FORM_SUBMIT_SELECTOR)
                    submit_btn = page.locator(sub_sel).first
                    with page.expect_navigation(wait_until="domcontentloaded", timeout=90000):
                        submit_btn.click(timeout=90000)

                    # Pause after submission so slow shared-hosting PHP backends finish committing media and DB rows.
                    page.wait_for_timeout(idle_sec * 1000)

                    lookup_title = versions[report_lang]["title"].strip()
                    created_id = _extract_created_id(page, rpa_cfg, lookup_title)
                    public_url = (
                        url_template.format(id=created_id, lang=report_lang)
                        if (url_template and created_id)
                        else None
                    )

                    res = CMSPublishResult(
                        site_key=site_key,
                        adapter_type=self.adapter_type,
                        created_url=public_url,
                        article_id=created_id,
                        submitted_at=dt_now.isoformat(),
                        post_submit_location=page.url,
                        notes=f"Published with {idle_sec}s post-submit idle",
                    )
                    results.append(res)
                    if on_published is not None:
                        on_published(art, res)
            finally:
                context.close()
                browser.close()

        return results
