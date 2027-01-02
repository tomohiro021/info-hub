from __future__ import annotations

import gzip
import html
import json
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from drive_sync import sync_snapshot

JST = ZoneInfo("Asia/Tokyo")
FRESHNESS_HOURS = 48
FEED_SLEEP_SEC = 0.6
OG_TIMEOUT_SEC = 6
OG_MAX_BYTES = 384 * 1024
OG_WORKERS = 6
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)

CATEGORY_FALLBACK_META: dict[str, tuple[str, str, str]] = {
    "it": ("#1e3a8a", "#0f172a", "IT NEWS"),
    "stocks": ("#065f46", "#052e16", "MARKET"),
    "trail": ("#9a3412", "#431407", "TRAIL & RUN"),
    "mountaineering": ("#334155", "#0f172a", "MOUNTAIN"),
}

KEYWORD_BOOSTS: dict[str, tuple[tuple[str, float], ...]] = {
    "it": (
        ("セキュリティ", 6.0),
        ("脆弱性", 7.0),
        ("ゼロデイ", 7.0),
        ("ランサムウェア", 7.0),
        ("サイバー", 5.0),
        ("障害", 5.0),
        ("パッチ", 5.0),
        ("生成AI", 6.0),
        ("AI", 4.0),
        ("LLM", 5.0),
        ("クラウド", 4.0),
        ("AWS", 5.0),
        ("Azure", 5.0),
        ("GCP", 5.0),
        ("Kubernetes", 5.0),
        ("Linux", 4.0),
        ("Python", 4.0),
        ("TypeScript", 4.0),
        ("オープンソース", 5.0),
        ("OSS", 5.0),
        ("公式", 4.0),
        ("ドキュメント", 4.0),
        ("API", 4.0),
        ("発表", 3.0),
        ("リリース", 4.0),
        ("新機能", 3.0),
        ("公開", 2.0),
        ("買収", 3.0),
    ),
    "stocks": (
        ("上方修正", 8.0),
        ("下方修正", 7.0),
        ("決算発表", 7.0),
        ("好決算", 7.0),
        ("増配", 7.0),
        ("自社株買い", 7.0),
        ("最高益", 6.0),
        ("増益", 5.0),
        ("減益", 4.0),
        ("半導体", 6.0),
        ("電線", 6.0),
        ("重工", 6.0),
        ("防衛", 6.0),
        ("個別株", 6.0),
        ("銀行", 5.0),
        ("メガバンク", 5.0),
        ("金融", 5.0),
        ("保険", 4.0),
        ("決算", 5.0),
        ("業績", 4.0),
        ("通期", 4.0),
        ("急騰", 4.0),
        ("急落", 4.0),
        ("IPO", 5.0),
        ("TOB", 5.0),
        ("上場", 3.0),
        ("配当", 3.0),
        ("日経平均", 4.0),
        ("TOPIX", 4.0),
        ("長期金利", 4.0),
        ("金利", 3.0),
    ),
    "trail": (
        ("トレイル", 6.0),
        ("トレラン", 6.0),
        ("マラソン", 4.0),
        ("ハーフマラソン", 4.0),
        ("大会", 3.0),
        ("レース", 4.0),
        ("シューズ", 4.0),
        ("新記録", 5.0),
        ("駅伝", 4.0),
        ("完走", 3.0),
        ("開催", 2.0),
        ("エントリー", 3.0),
    ),
    "mountaineering": (
        ("登山", 5.0),
        ("遭難", 6.0),
        ("救助", 5.0),
        ("山行", 5.0),
        ("富士山", 4.0),
        ("アルプス", 5.0),
        ("滑落", 5.0),
        ("大雪", 4.0),
        ("吹雪", 4.0),
        ("ヤマップ", 5.0),
        ("YAMAP", 5.0),
        ("山小屋", 4.0),
        ("雪山", 5.0),
        ("紅葉", 3.0),
    ),
}

# --- 株カテゴリ: 投信・REIT 定型ページ判定 ---
STOCK_FUND_BOILERPLATE_TERMS = (
    "投資信託", "投信", "基準価格", "基準価額", "分配金", "reit", "リート",
    "ファンド情報", "毎月決算型", "年4回決算型", "年2回決算型", "年1回決算型",
    "年6回決算型", "年12回決算型", "隔月決算型", "ファンド（", "ファンド(",
)
STOCK_FUND_URL_PATTERNS = (
    "/fund/", "/funds/", "/reit/", "finance.yahoo.co.jp/quote/",
)
STOCK_FUND_EXCEPTION_TERMS = (
    "上方修正", "下方修正", "増配", "減配", "自社株買い", "決算発表", "好決算",
    "日経平均", "topix", "nyダウ", "s&p", "ナスダック", "nasdaq", "長期金利",
    "政策金利", "金利", "利上げ", "利下げ", "fomc", "日銀", "frb",
)

# --- 株カテゴリ: 無関係NGワード & 整合キーワード ---
STOCK_NG_TERMS = (
    "ウイスキー", "ウィスキー", "グルメ", "ランチ", "ディナー", "レストラン",
    "カフェ", "観光", "旅行", "ホテル", "温泉", "旅館", "福袋", "スイーツ",
    "ラーメン", "寿司", "ビール", "ワイン", "日本酒", "焼酎", "ファッション",
    "コスメ", "占い", "映画", "アニメ", "ゲーム", "エンタメ", "芸能",
    "アイドル", "レシピ", "弁当", "おせち", "初詣", "動物園", "水族館",
    "パチンコ", "スロット", "競馬", "競艇", "競輪", "宝くじ", "スニーカー",
    "フリース", "インソール", "収納ボックス", "ハンドメイド",
)
STOCK_REQUIRED_TERMS = (
    "株", "決算", "業績", "上方修正", "下方修正", "増配", "減配", "配当",
    "自社株買い", "営業利益", "経常利益", "最終利益", "純利益", "売上高",
    "指数", "日経", "topix", "ダウ", "s&p", "ナスダック", "nasdaq",
    "金利", "国債", "債券", "為替", "円高", "円安", "ドル円",
    "市場", "市況", "相場", "銘柄", "証券", "上場", "ipo", "tob",
    "半導体", "電線", "重工", "防衛", "銀行", "金融", "保険", "メガバンク",
    "自動車", "製造業", "景気", "インフレ", "利上げ", "利下げ", "日銀",
    "frb", "fomc", "経済", "投資", "先物", "ny市場", "東京市場",
)

# --- ITカテゴリ: まとめ・個人ブログ・エンタメノイズ除外/減点 ---
IT_BLOCKED_SOURCES = (
    "ゴールデンタイムズ", "楽天ブログ", "はてな匿名ダイアリー", "痛いニュース",
    "vipper", "ハムスター速報", "ニュー速", "togetter", "ガールズちゃんねる",
    "まとめサイト", "まとめ速報", "2chまとめ", "5chまとめ", "なんj",
)
IT_BLOCKED_URL_PATTERNS = (
    "plaza.rakuten.co.jp", "anond.hatelabo.jp", "blog.livedoor.jp",
    "goldennews", "togetter.com", "fc2.com", "ameblo.jp", "2ch.sc", "5ch.net",
)
IT_NOISE_TITLE_PATTERNS = (
    "記事一覧（", "ランキングtop", "着物姿", "フリース", "インソール",
    "収納ボックス", "ハンドメイド", "ワークマン", "楽天お買い物マラソン",
    "タイムセール", "まとめ読みebook", "オフショット", "紅白",
)
IT_TRUSTED_SOURCES = (
    "itmedia", "atmarkit", "@it", "publickey", "gigazine", "cnet", "zdnet",
    "impress", "watch", "techcrunch", "gihyo", "nikkei xtech", "日経クロステック",
    "ascii", "codezine", "enterprisezine", "security", "ipa", "jpcert",
    "microsoft", "google", "aws", "amazon", "github", "cloudflare", "mozilla",
)
IT_TRUSTED_URL_DOMAINS = (
    "itmedia.co.jp", "atmarkit.itmedia.co.jp", "publickey1.jp", "gigazine.net",
    "japan.cnet.com", "japan.zdnet.com", "impress.co.jp", "gihyo.jp",
    "xtech.nikkei.com", "ascii.jp", "codezine.jp", "enterprisezine.jp",
    "ipa.go.jp", "jpcert.or.jp", "microsoft.com", "googleblog.com",
    "aws.amazon.com", "github.blog", "cloudflare.com", "mozilla.org",
)
IT_LOW_SIGNAL_SOURCES = (
    "ねとらぼ", "キーマンズネット", "note",
)

TRACKING_QUERY_KEYS = {
    "oc", "fbclid", "gclid", "mc_cid", "mc_eid", "ref", "source",
}

CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
XML_DECL_ENCODING_RE = re.compile(
    r'(<\?xml[^>]*encoding=["\'])([^"\']+)(["\'][^>]*\?>)',
    re.IGNORECASE,
)
META_CHARSET_RE = re.compile(
    r'<meta[^>]+charset=["\']?\s*([A-Za-z0-9._-]+)',
    re.IGNORECASE,
)
META_CONTENT_TYPE_RE = re.compile(
    r'<meta[^>]+http-equiv=["\']content-type["\'][^>]+content=["\'][^"\']*charset=([A-Za-z0-9._-]+)',
    re.IGNORECASE,
)
OG_IMAGE_PATTERNS = (
    re.compile(
        r'<meta[^>]+(?:property|name)=["\']og:image(?::secure_url)?["\'][^>]+content=["\']([^"\']+)["\']',
        re.IGNORECASE,
    ),
    re.compile(
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\']og:image(?::secure_url)?["\']',
        re.IGNORECASE,
    ),
    re.compile(
        r'<meta[^>]+(?:property|name)=["\']twitter:image(?::src)?["\'][^>]+content=["\']([^"\']+)["\']',
        re.IGNORECASE,
    ),
    re.compile(
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\']twitter:image(?::src)?["\']',
        re.IGNORECASE,
    ),
    re.compile(
        r'<link[^>]+rel=["\']image_src["\'][^>]+href=["\']([^"\']+)["\']',
        re.IGNORECASE,
    ),
)
TITLE_SOURCE_SPLIT_RE = re.compile(r"\s+[-|｜]\s+([^|｜\-]{1,40})$")
NORM_PUNCT_RE = re.compile(r"[\s\W_]+", re.UNICODE)


def _local_name(tag: str) -> str:
    return tag.split("}", 1)[-1].lower()


def _fallback_image_uri(category: str) -> str:
    c1, c2, label = CATEGORY_FALLBACK_META.get(category, ("#334155", "#0f172a", "NEWS"))
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 360">'
        f'<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
        f'<stop offset="0%" stop-color="{c1}"/>'
        f'<stop offset="100%" stop-color="{c2}"/>'
        f'</linearGradient></defs>'
        f'<rect width="640" height="360" fill="url(#g)"/>'
        f'<circle cx="520" cy="80" r="120" fill="rgba(255,255,255,0.06)"/>'
        f'<circle cx="110" cy="300" r="95" fill="rgba(255,255,255,0.05)"/>'
        f'<text x="320" y="192" text-anchor="middle" fill="rgba(255,255,255,0.9)" '
        f'font-family="Segoe UI,Hiragino Sans,Noto Sans JP,sans-serif" '
        f'font-size="40" font-weight="700" letter-spacing="4">{html.escape(label)}</text>'
        f'</svg>'
    )
    return "data:image/svg+xml;utf8," + urllib.parse.quote(svg, safe="")


def _decompress_if_needed(raw_bytes: bytes, content_encoding: str | None) -> bytes:
    enc = (content_encoding or "").lower()
    if "gzip" in enc or raw_bytes[:2] == b"\x1f\x8b":
        try:
            return gzip.decompress(raw_bytes)
        except Exception:
            return raw_bytes
    return raw_bytes


def _decode_bytes(raw_bytes: bytes, content_type: str | None = None, is_xml: bool = False) -> str:
    if raw_bytes.startswith(b"\xef\xbb\xbf"):
        return raw_bytes[3:].decode("utf-8", errors="replace")

    candidates: list[str] = []

    if content_type:
        m = re.search(r"charset=([A-Za-z0-9._-]+)", content_type, re.IGNORECASE)
        if m:
            candidates.append(m.group(1))

    head_ascii = raw_bytes[:2048].decode("ascii", errors="ignore")
    if is_xml:
        m = re.search(r'encoding=["\']([A-Za-z0-9._-]+)["\']', head_ascii, re.IGNORECASE)
        if m:
            candidates.append(m.group(1))
    else:
        m = META_CHARSET_RE.search(head_ascii) or META_CONTENT_TYPE_RE.search(head_ascii)
        if m:
            candidates.append(m.group(1))

    candidates.extend(["utf-8", "cp932", "shift_jis", "euc-jp", "iso-2022-jp"])

    seen: set[str] = set()
    best_text: str | None = None
    best_replacement = 10**9

    for enc in candidates:
        norm_enc = enc.strip().lower()
        if not norm_enc or norm_enc in seen:
            continue
        seen.add(norm_enc)
        try:
            text = raw_bytes.decode(norm_enc, errors="strict")
            return text
        except LookupError:
            continue
        except UnicodeDecodeError:
            text = raw_bytes.decode(norm_enc, errors="replace")
            rep_count = text.count("\ufffd")
            if rep_count < best_replacement:
                best_replacement = rep_count
                best_text = text

    return best_text if best_text is not None else raw_bytes.decode("utf-8", errors="replace")


def _clean_text(raw: str | None) -> str:
    if not raw:
        return ""
    text = html.unescape(raw)
    text = CONTROL_CHARS_RE.sub("", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _split_title_and_source(title: str, feed_source: str | None = None) -> tuple[str, str]:
    cleaned = _clean_text(title)
    source = _clean_text(feed_source) if feed_source else ""
    m = TITLE_SOURCE_SPLIT_RE.search(cleaned)
    if m:
        candidate_src = m.group(1).strip()
        base_title = cleaned[: m.start()].strip()
        if base_title and len(base_title) >= 6:
            if not source:
                source = candidate_src
            return base_title, source
    return cleaned, source


def _parse_published_dt(raw: str | None) -> datetime | None:
    if not raw:
        return None
    raw = raw.strip()
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(JST)
    except Exception:
        pass
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(JST)
    except Exception:
        return None


def _normalize_url(url: str) -> str:
    if not url:
        return ""
    parsed = urllib.parse.urlsplit(url.strip())
    scheme = parsed.scheme.lower()
    netloc = parsed.netloc.lower()
    if netloc.startswith("www."):
        netloc = netloc[4:]
    path = parsed.path.rstrip("/")
    query_pairs = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
        if not k.lower().startswith("utm_") and k.lower() not in TRACKING_QUERY_KEYS
    ]
    query_pairs.sort()
    query = urllib.parse.urlencode(query_pairs)
    return urllib.parse.urlunsplit((scheme, netloc, path, query, ""))


def _normalize_title_key(title: str) -> str:
    base, _ = _split_title_and_source(title)
    norm = unicodedata.normalize("NFKC", base).lower()
    return NORM_PUNCT_RE.sub("", norm)


def _titles_are_similar(key_a: str, key_b: str) -> bool:
    if not key_a or not key_b:
        return False
    if key_a == key_b:
        return True
    shorter, longer = (key_a, key_b) if len(key_a) <= len(key_b) else (key_b, key_a)
    if len(shorter) >= 12 and shorter in longer:
        return True
    ratio = SequenceMatcher(None, key_a, key_b).ratio()
    return ratio >= 0.72


def _check_category_filter(category: str, title: str, source: str, url: str) -> str | None:
    """Return exclusion reason string if entry should be filtered out, else None."""
    title_l = unicodedata.normalize("NFKC", title).lower()
    source_l = unicodedata.normalize("NFKC", source).lower()
    url_l = (url or "").lower()

    if category == "stocks":
        # 1. Fund / REIT boilerplate exclusion (with genuine market/earnings exceptions)
        is_fund = any(term in title_l or term in url_l for term in STOCK_FUND_BOILERPLATE_TERMS) or any(
            pat in url_l for pat in STOCK_FUND_URL_PATTERNS
        )
        if is_fund:
            has_exception = any(exc in title_l for exc in STOCK_FUND_EXCEPTION_TERMS)
            if not has_exception:
                return "stocks_fund_reit"
            # Even with exception terms, boilerplate fund quote titles like
            # "基準価格・投資信託情報" or "(毎月決算型)" / "(年4回決算型)" stay excluded.
            if any(bp in title_l for bp in ("基準価格", "基準価額", "投資信託情報", "毎月決算型", "年4回決算型")):
                return "stocks_fund_reit"

        # 2. Unrelated NG words
        if any(ng in title_l for ng in STOCK_NG_TERMS):
            return "stocks_ng_topic"

        # 3. Category relevance check
        if not any(req in title_l for req in STOCK_REQUIRED_TERMS):
            return "stocks_off_topic"

    elif category == "it":
        # 1. Matome / personal blog sources and domains
        if any(bs in source_l or bs in title_l for bs in IT_BLOCKED_SOURCES):
            return "it_blog_matome"
        if any(bd in url_l for bd in IT_BLOCKED_URL_PATTERNS):
            return "it_blog_matome"
        # 2. Obvious non-tech / lifestyle / archive pages
        if any(np in title_l for np in IT_NOISE_TITLE_PATTERNS):
            return "it_non_tech_noise"

    return None


def _extract_feed_image(item: ET.Element) -> str | None:
    for child in item.iter():
        name = _local_name(child.tag)
        if name in ("thumbnail", "content"):
            media_type = child.attrib.get("type", "").lower()
            medium = child.attrib.get("medium", "").lower()
            img_url = child.attrib.get("url", "").strip()
            if img_url and (name == "thumbnail" or medium == "image" or media_type.startswith("image/")):
                if img_url.startswith(("http://", "https://")):
                    return img_url
        elif name == "enclosure":
            media_type = child.attrib.get("type", "").lower()
            img_url = child.attrib.get("url", "").strip()
            if img_url and media_type.startswith("image/") and img_url.startswith(("http://", "https://")):
                return img_url
    return None


def _is_usable_image_url(url: str) -> bool:
    if not url or not url.startswith(("http://", "https://")):
        return False
    lowered = url.lower()
    if any(bad in lowered for bad in ("gstatic.com/images/branding", "lh3.googleusercontent.com/j6_cofb")):
        return False
    return True


def _is_google_news_article_url(url: str) -> bool:
    if not url:
        return False
    parsed = urllib.parse.urlsplit(url)
    host = parsed.netloc.lower()
    return host.endswith("news.google.com") and ("/articles/" in parsed.path or "/rss/articles/" in parsed.path)


def _extract_gnews_article_id(url: str) -> str | None:
    parsed = urllib.parse.urlsplit(url)
    parts = [p for p in parsed.path.split("/") if p]
    for i, part in enumerate(parts):
        if part == "articles" and i + 1 < len(parts):
            return parts[i + 1]
    return None


def _resolve_google_news_url(url: str, timeout_sec: int = OG_TIMEOUT_SEC) -> str:
    if not _is_google_news_article_url(url):
        return url
    art_id = _extract_gnews_article_id(url)
    if not art_id:
        return url

    sg_val: str | None = None
    ts_val: str | None = None

    for candidate in (
        f"https://news.google.com/rss/articles/{art_id}?hl=ja&gl=JP&ceid=JP:ja",
        f"https://news.google.com/articles/{art_id}?hl=ja&gl=JP&ceid=JP:ja",
    ):
        try:
            req = urllib.request.Request(
                candidate,
                headers={
                    "User-Agent": BROWSER_USER_AGENT,
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                    "Accept-Language": "ja,en-US;q=0.9,en;q=0.8",
                    "Accept-Encoding": "gzip",
                },
            )
            with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                raw_bytes = resp.read(OG_MAX_BYTES)
                raw_bytes = _decompress_if_needed(raw_bytes, resp.headers.get("Content-Encoding"))
                page_html = _decode_bytes(raw_bytes, content_type=resp.headers.get("Content-Type"), is_xml=False)
            sg_match = re.search(r'data-n-a-sg="([^"]+)"', page_html)
            ts_match = re.search(r'data-n-a-ts="([^"]+)"', page_html)
            if sg_match and ts_match:
                sg_val = sg_match.group(1)
                ts_val = ts_match.group(1)
                break
        except Exception:
            continue

    if not sg_val or not ts_val:
        return url

    try:
        rpc_payload = [
            "garturlreq",
            [
                ["X", "X", ["X", "X"], None, None, 1, 1, "JP:ja", None, 1, None, None, None, None, None, 0, 1],
                "X",
                "X",
                1,
                [1, 1, 1],
                1,
                1,
                None,
                0,
                0,
                None,
                0,
            ],
            art_id,
            int(ts_val),
            sg_val,
        ]
        f_req = json.dumps([[["Fbv4je", json.dumps(rpc_payload), None, "generic"]]])
        body = urllib.parse.urlencode({"f.req": f_req}).encode("utf-8")
        req2 = urllib.request.Request(
            "https://news.google.com/_/DotsSplashUi/data/batchexecute?rpcids=Fbv4je",
            data=body,
            headers={
                "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
                "User-Agent": BROWSER_USER_AGENT,
                "Accept-Language": "ja,en-US;q=0.9,en;q=0.8",
                "Accept-Encoding": "gzip",
            },
            method="POST",
        )
        with urllib.request.urlopen(req2, timeout=timeout_sec) as resp2:
            raw2 = resp2.read()
            raw2 = _decompress_if_needed(raw2, resp2.headers.get("Content-Encoding"))
            resp_text = raw2.decode("utf-8", errors="replace")

        for line in resp_text.splitlines():
            if "garturlres" not in line:
                continue
            outer = json.loads(line)
            inner = json.loads(outer[0][2])
            if isinstance(inner, list) and len(inner) >= 2 and isinstance(inner[1], str):
                resolved = inner[1].strip()
                if resolved.startswith(("http://", "https://")):
                    return resolved
    except Exception:
        pass

    return url


def _fetch_og_image(url: str, timeout_sec: int) -> str | None:
    if not url or not url.startswith(("http://", "https://")):
        return None
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": BROWSER_USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "ja,en-US;q=0.9,en;q=0.8",
            "Accept-Encoding": "gzip",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            final_url = resp.geturl()
            content_type = resp.headers.get("Content-Type", "")
            if content_type and "html" not in content_type.lower() and "xml" not in content_type.lower():
                return None
            raw_bytes = resp.read(OG_MAX_BYTES)
            raw_bytes = _decompress_if_needed(raw_bytes, resp.headers.get("Content-Encoding"))
            page_text = _decode_bytes(raw_bytes, content_type=content_type, is_xml=False)
    except Exception:
        return None

    for pattern in OG_IMAGE_PATTERNS:
        m = pattern.search(page_text)
        if not m:
            continue
        candidate = html.unescape(m.group(1).strip())
        abs_url = urllib.parse.urljoin(final_url, candidate)
        if _is_usable_image_url(abs_url):
            return abs_url
    return None


def _resolve_and_fetch_image(rec: dict[str, Any], timeout_sec: int) -> tuple[str, str | None]:
    resolved_url = _resolve_google_news_url(rec["url"], timeout_sec=timeout_sec)
    img_url = rec.get("image_url")
    if not img_url:
        img_url = _fetch_og_image(resolved_url, timeout_sec=timeout_sec)
    return resolved_url, img_url


def _parse_xml_text(xml_text: str) -> ET.Element:
    sanitized = XML_DECL_ENCODING_RE.sub(r"\1utf-8\3", xml_text, count=1)
    sanitized = sanitized.lstrip("\ufeff \t\r\n")
    return ET.fromstring(sanitized.encode("utf-8"))


def _fetch_feed(url: str, timeout_sec: int, user_agent: str) -> list[dict[str, Any]]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": user_agent,
            "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*",
            "Accept-Encoding": "gzip",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        raw_bytes = resp.read()
        raw_bytes = _decompress_if_needed(raw_bytes, resp.headers.get("Content-Encoding"))
        xml_text = _decode_bytes(raw_bytes, content_type=resp.headers.get("Content-Type"), is_xml=True)

    root = _parse_xml_text(xml_text)
    entries: list[dict[str, Any]] = []

    for item in root.iter():
        if _local_name(item.tag) != "item":
            continue
        title = ""
        link = ""
        source = ""
        published_dt: datetime | None = None
        for child in item:
            name = _local_name(child.tag)
            text = _clean_text(child.text)
            if name == "title" and text:
                title = text
            elif name == "link" and text:
                link = text
            elif name == "source" and text:
                source = text
            elif name in ("pubdate", "date") and text:
                published_dt = _parse_published_dt(text)
        if title and link:
            entries.append(
                {
                    "title": title,
                    "source": source,
                    "url": link,
                    "published_dt": published_dt,
                    "image_url": _extract_feed_image(item),
                }
            )

    if entries:
        return entries

    for entry in root.iter():
        if _local_name(entry.tag) != "entry":
            continue
        title = ""
        link = ""
        source = ""
        published_dt = None
        for child in entry:
            name = _local_name(child.tag)
            if name == "title":
                t = _clean_text(child.text)
                if t:
                    title = t
            elif name == "link":
                href = child.attrib.get("href", "").strip()
                rel = child.attrib.get("rel", "alternate")
                if href and (rel in ("alternate", "") or not link):
                    link = href
            elif name == "source":
                for sc in child:
                    if _local_name(sc.tag) == "title" and _clean_text(sc.text):
                        source = _clean_text(sc.text)
                        break
            elif name in ("updated", "published"):
                t = _clean_text(child.text)
                if t:
                    published_dt = _parse_published_dt(t)
        if title and link:
            entries.append(
                {
                    "title": title,
                    "source": source,
                    "url": link,
                    "published_dt": published_dt,
                    "image_url": _extract_feed_image(entry),
                }
            )

    return entries


def _compute_score(
    category: str,
    title: str,
    source: str,
    url: str,
    mention_count: int,
    published_dt: datetime,
    now_jst: datetime,
) -> float:
    age_hours = max(0.0, (now_jst - published_dt).total_seconds() / 3600.0)
    freshness = 40.0 * max(0.0, 1.0 - age_hours / float(FRESHNESS_HOURS))

    mention_score = min(30.0, 8.0 + max(0, mention_count - 1) * 11.0)

    title_u = unicodedata.normalize("NFKC", title).upper()
    keyword_score = 0.0
    for kw, weight in KEYWORD_BOOSTS.get(category, ()):
        if kw.upper() in title_u:
            keyword_score += weight
    keyword_score = min(25.0, keyword_score)

    source_adj = 0.0
    src_l = (source or "").lower()
    url_l = (url or "").lower()
    if category == "it":
        if any(ts in src_l for ts in IT_TRUSTED_SOURCES) or any(td in url_l for td in IT_TRUSTED_URL_DOMAINS):
            source_adj += 8.0
        if any(ls in src_l for ls in IT_LOW_SIGNAL_SOURCES):
            source_adj -= 12.0
    elif category == "stocks":
        if any(s in src_l for s in ("日経", "nikkei", "bloomberg", "reuters", "ロイター", "株探", "kabutan", "みんかぶ", "東洋経済", "ダイヤモンド")):
            source_adj += 5.0

    total = max(0.0, min(100.0, freshness + mention_score + keyword_score + source_adj))
    return round(total, 1)


def _deduplicate_entries(raw_entries: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    clusters: list[dict[str, Any]] = []
    seen_urls: dict[str, dict[str, Any]] = {}
    merged_count = 0

    for entry in raw_entries:
        norm_url = _normalize_url(entry["url"])
        title_key = _normalize_title_key(entry["title"])
        pub_dt: datetime = entry["published_dt"]

        matched: dict[str, Any] | None = None
        if norm_url and norm_url in seen_urls:
            matched = seen_urls[norm_url]
        elif title_key:
            for existing in clusters:
                if _titles_are_similar(title_key, existing["_title_key"]):
                    matched = existing
                    break

        if matched is not None:
            merged_count += 1
            matched["mention_count"] += 1
            if norm_url:
                seen_urls[norm_url] = matched
            if not matched.get("image_url") and entry.get("image_url"):
                matched["image_url"] = entry["image_url"]
            if pub_dt > matched["published_dt"]:
                matched["published_dt"] = pub_dt
                matched["url"] = entry["url"]
                matched["title"] = entry["title"]
                if entry.get("source"):
                    matched["source"] = entry["source"]
                matched["source_feed"] = entry["source_feed"]
            continue

        item = {
            "category": entry["category"],
            "title": entry["title"],
            "source": entry.get("source", ""),
            "url": entry["url"],
            "source_feed": entry["source_feed"],
            "published_dt": pub_dt,
            "image_url": entry.get("image_url"),
            "mention_count": 1,
            "_title_key": title_key,
        }
        clusters.append(item)
        if norm_url:
            seen_urls[norm_url] = item

    return clusters, merged_count


def main() -> None:
    config_path = Path("config/feeds.json")
    config = json.loads(config_path.read_text(encoding="utf-8-sig"))

    limit = int(config.get("limit_per_category", 10))
    timeout_sec = int(config.get("timeout_sec", 15))
    user_agent = str(config.get("user_agent", "info-hub-bot/1.0"))
    categories: dict[str, list[str]] = config.get("categories", {})

    now_jst = datetime.now(JST)
    cutoff_dt = now_jst - timedelta(hours=FRESHNESS_HOURS)
    snapshot_stamp = now_jst.strftime("%Y%m%d_%H%M")
    snapshot_name = f"snapshot_{snapshot_stamp}.json"

    items: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    resolve_targets: list[dict[str, Any]] = []
    filter_stats: dict[str, dict[str, Any]] = {}

    for category, urls in categories.items():
        raw_cat_entries: list[dict[str, Any]] = []
        raw_total = 0
        stale_dropped = 0
        excluded_reasons: dict[str, int] = {}

        for feed_idx, url in enumerate(urls):
            if feed_idx > 0:
                time.sleep(FEED_SLEEP_SEC)
            try:
                entries = _fetch_feed(url, timeout_sec=timeout_sec, user_agent=user_agent)
            except Exception as exc:
                errors.append({"category": category, "url": url, "error": str(exc)})
                continue

            for entry in entries:
                raw_total += 1
                pub_dt = entry.get("published_dt")
                if pub_dt is None:
                    stale_dropped += 1
                    continue
                if pub_dt < cutoff_dt or pub_dt > now_jst + timedelta(hours=6):
                    stale_dropped += 1
                    continue
                base_title, source = _split_title_and_source(entry["title"], entry.get("source"))
                if not base_title:
                    continue
                reason = _check_category_filter(category, base_title, source, entry["url"])
                if reason:
                    excluded_reasons[reason] = excluded_reasons.get(reason, 0) + 1
                    continue
                raw_cat_entries.append(
                    {
                        "category": category,
                        "title": base_title,
                        "source": source,
                        "url": entry["url"],
                        "source_feed": url,
                        "published_dt": pub_dt,
                        "image_url": entry.get("image_url"),
                    }
                )

        deduped, merged_dups = _deduplicate_entries(raw_cat_entries)
        for d in deduped:
            d["score"] = _compute_score(
                category=category,
                title=d["title"],
                source=d.get("source", ""),
                url=d["url"],
                mention_count=d["mention_count"],
                published_dt=d["published_dt"],
                now_jst=now_jst,
            )

        deduped.sort(key=lambda x: (-x["score"], -x["published_dt"].timestamp()))
        top_items = deduped[:limit]

        filter_stats[category] = {
            "raw_entries": raw_total,
            "stale_or_invalid_date": stale_dropped,
            "excluded": excluded_reasons,
            "dedup_merged": merged_dups,
            "candidates": len(deduped),
            "selected": len(top_items),
        }

        for idx, d in enumerate(top_items, start=1):
            record: dict[str, Any] = {
                "category": category,
                "rank": idx,
                "score": d["score"],
                "mention_count": d["mention_count"],
                "title": d["title"],
                "source": d.get("source", ""),
                "url": d["url"],
                "source_feed": d["source_feed"],
                "published_at": d["published_dt"].isoformat(),
                "image_url": d.get("image_url") if _is_usable_image_url(d.get("image_url") or "") else None,
                "is_fallback_image": False,
            }
            items.append(record)
            if not record["image_url"] or _is_google_news_article_url(record["url"]):
                resolve_targets.append(record)

    if resolve_targets:
        with ThreadPoolExecutor(max_workers=OG_WORKERS) as executor:
            future_map = {
                executor.submit(_resolve_and_fetch_image, rec, OG_TIMEOUT_SEC): rec
                for rec in resolve_targets
            }
            for future in as_completed(future_map):
                rec = future_map[future]
                try:
                    resolved_url, og_img = future.result()
                except Exception:
                    resolved_url, og_img = rec["url"], None
                if resolved_url:
                    rec["url"] = resolved_url
                if og_img:
                    rec["image_url"] = og_img

    for rec in items:
        if not rec["image_url"]:
            rec["image_url"] = _fallback_image_uri(rec["category"])
            rec["is_fallback_image"] = True

    payload = {
        "generated_at_jst": now_jst.isoformat(),
        "snapshot_file": snapshot_name,
        "limit_per_category": limit,
        "freshness_hours": FRESHNESS_HOURS,
        "total_items": len(items),
        "filter_stats": filter_stats,
        "items": items,
        "feed_errors": errors,
    }

    public_dir = Path("public")
    public_dir.mkdir(parents=True, exist_ok=True)
    (public_dir / "snapshot.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    drive_result = sync_snapshot(payload, snapshot_name=snapshot_name)
    print(
        f"Synced {len(items)} items (errors={len(errors)}) "
        f"snapshot={drive_result['snapshot_path']} latest={drive_result['latest_path']}"
    )
    for cat, st in filter_stats.items():
        print(
            f"  [{cat}] raw={st['raw_entries']} stale={st['stale_or_invalid_date']} "
            f"excluded={st['excluded']} merged={st['dedup_merged']} "
            f"candidates={st['candidates']} selected={st['selected']}"
        )


if __name__ == "__main__":
    main()
