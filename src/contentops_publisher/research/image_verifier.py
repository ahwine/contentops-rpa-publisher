"""Image policy verification, transparency rejection, and size-capped JPEG preparation."""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import httpx
from PIL import Image

from contentops_publisher.config import load_sites_config
from contentops_publisher.validation.link_checker import DEFAULT_HEADERS


@dataclass(frozen=True)
class PreparedImage:
    local_path: Path
    source_url: str | None
    width: int
    height: int
    size_kb: float
    was_compressed: bool


def host_matches_domains(host: str, domains: set[str] | list[str]) -> bool:
    clean_host = host.strip().lower()
    if not clean_host:
        return False
    return any(clean_host == d.lower() or clean_host.endswith("." + d.lower()) for d in domains)


def has_transparent_background(img: Image.Image) -> bool:
    if img.mode in ("RGBA", "LA"):
        return img.getchannel("A").getextrema()[0] < 255
    if img.mode == "P" and "transparency" in img.info:
        return img.convert("RGBA").getchannel("A").getextrema()[0] < 255
    return False


def _compress_jpeg_to_limit(img: Image.Image, max_bytes: int) -> tuple[bytes, int, int]:
    cur_img = img
    buf = io.BytesIO()
    for scale in (1.0, 0.85, 0.70, 0.55):
        if scale < 1.0:
            w, h = img.size
            new_w = max(480, int(w * scale))
            new_h = max(int(new_w * (h / float(w))), 1)
            cur_img = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
        for quality in (88, 80, 72, 64, 56, 48):
            buf = io.BytesIO()
            cur_img.save(buf, format="JPEG", quality=quality, optimize=True)
            if buf.tell() <= max_bytes:
                return buf.getvalue(), cur_img.size[0], cur_img.size[1]
    raise ValueError(f"Unable to compress image below {max_bytes / 1024:.0f} KB (last {buf.tell() / 1024:.1f} KB)")


def prepare_and_verify_image(
    *,
    site_key: str,
    dest_path: Path,
    image_url: str | None = None,
    local_source_path: Path | None = None,
    max_width: int = 1080,
    project_root: Path | None = None,
) -> PreparedImage:
    cfg = load_sites_config(root=project_root)
    defaults = cfg.get("defaults", {})
    site = cfg["sites"][site_key]

    max_kb = int(site.get("max_image_size_kb", defaults.get("max_image_size_kb", 300)))
    reject_transparent = bool(site.get("reject_transparent_images", defaults.get("reject_transparent_images", True)))
    require_horizontal = site.get("image_orientation", "horizontal") == "horizontal"
    allowed_domains = set(site.get("allowed_image_domains", []))
    allowed_external = set(site.get("allowed_external_image_domains", []))
    allow_ai = bool(site.get("allow_ai_generated_images", False))
    rule = site.get("image_rule", "official_domain_only")

    if image_url:
        host = (urlparse(image_url).hostname or "").lower()
        if rule == "official_domain_only":
            if not host_matches_domains(host, allowed_domains):
                raise ValueError(
                    f"{site_key}: image URL '{image_url}' rejected; allowed domains: {sorted(allowed_domains)}"
                )
        elif rule == "whitelisted_external_priority_with_official_fallback":
            permitted = allowed_domains | allowed_external
            if not host_matches_domains(host, permitted):
                raise ValueError(
                    f"{site_key}: image URL '{image_url}' rejected; allowed official={sorted(allowed_domains)}, external={sorted(allowed_external)}"
                )
        with httpx.Client(headers=DEFAULT_HEADERS, timeout=25.0) as client:
            resp = client.get(image_url, follow_redirects=True)
            if resp.status_code != 200:
                raise RuntimeError(f"Failed to download image {image_url}: HTTP {resp.status_code}")
            ctype = (resp.headers.get("content-type") or "").lower()
            if "image/" not in ctype:
                raise ValueError(f"URL {image_url} did not return an image content-type ({ctype})")
            raw_bytes = resp.content
    elif local_source_path:
        if rule == "official_domain_only" or (not allow_ai and rule != "any_local_allowed"):
            raise ValueError(
                f"{site_key}: local/AI image '{local_source_path}' rejected without a permitted source URL."
            )
        raw_bytes = local_source_path.read_bytes()
    else:
        raise ValueError("Either image_url or local_source_path must be provided.")

    img = Image.open(io.BytesIO(raw_bytes))
    width, height = img.size
    if require_horizontal and width < height:
        raise ValueError(f"Image must be horizontal or square (width >= height), got {width}x{height}")
    if reject_transparent and has_transparent_background(img):
        raise ValueError("Image has a transparent background (alpha channel), which is disallowed by policy.")

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    was_compressed = False

    if width > max_width:
        ratio = max_width / float(width)
        img = img.resize((max_width, int(height * ratio)), Image.Resampling.LANCZOS)
        width, height = img.size
        was_compressed = True

    is_jpeg = (img.format or "").upper() == "JPEG"
    if is_jpeg and len(raw_bytes) <= max_kb * 1024 and not was_compressed:
        dest_path.write_bytes(raw_bytes)
        final_size = len(raw_bytes)
    else:
        if img.mode in ("RGBA", "LA", "P"):
            bg = Image.new("RGB", img.size, (255, 255, 255))
            if img.mode == "P":
                img = img.convert("RGBA")
            bg.paste(img, mask=img.split()[-1] if "A" in img.mode else None)
            img = bg
        elif img.mode != "RGB":
            img = img.convert("RGB")

        dest_path = dest_path.with_suffix(".jpg")
        final_bytes, width, height = _compress_jpeg_to_limit(img, max_kb * 1024)
        dest_path.write_bytes(final_bytes)
        final_size = len(final_bytes)
        was_compressed = True

    return PreparedImage(
        local_path=dest_path,
        source_url=image_url,
        width=width,
        height=height,
        size_kb=round(final_size / 1024.0, 2),
        was_compressed=was_compressed,
    )
