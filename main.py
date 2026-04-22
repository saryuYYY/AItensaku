from __future__ import annotations

import argparse
import json
import re
import ssl
import sys
import webbrowser
from dataclasses import asdict, dataclass, field
from html import escape, unescape
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

try:
    from bs4 import BeautifulSoup, Tag
except ImportError:
    BeautifulSoup = None
    Tag = Any

try:
    from readability import Document
except ImportError:
    Document = None


MAX_SCORES = {
    "query_match": 20,
    "answer_first": 20,
    "structure": 25,
    "reusability": 15,
    "trust": 10,
    "extract_value": 10,
}

STOPWORDS = {
    "the",
    "and",
    "for",
    "with",
    "that",
    "this",
    "from",
    "into",
    "about",
    "your",
    "what",
    "when",
    "where",
    "which",
    "how",
    "why",
    "is",
    "are",
    "was",
    "were",
    "to",
    "of",
    "a",
    "an",
    "on",
    "in",
    "or",
    "as",
    "by",
    "be",
    "can",
    "will",
    "if",
    "at",
    "it",
    "its",
    "これ",
    "それ",
    "この",
    "その",
    "ため",
    "から",
    "まで",
    "です",
    "ます",
    "した",
    "して",
    "いる",
    "ある",
    "なる",
    "また",
    "など",
    "について",
    "こと",
    "もの",
    "よう",
}

ANSWER_FIRST_MARKERS = [
    "結論",
    "要点",
    "まず答え",
    "先に答え",
    "ポイント",
    "要約",
    "summary",
    "in short",
    "とは",
    "大きく",
    "次の",
]

STRUCTURE_MARKERS = [
    "FAQ",
    "よくある質問",
    "手順",
    "ステップ",
    "比較",
    "一覧",
    "表",
    "チェックリスト",
    "向いている人",
    "まとめ",
]

TITLE_BOOSTER_WORDS = [
    "おすすめ",
    "人気",
    "比較",
    "選び方",
    "違い",
    "ランキング",
    "用途別",
    "初心者",
    "完全ガイド",
    "ポイント",
    "注意点",
    "結論",
]

AUTHORITY_MARKERS = [
    "公式",
    "公的",
    "一次情報",
    "原典",
    "ライセンス",
    "認証",
    "特許",
    "商標",
    "ブランド",
    "監修",
]

TRUST_MARKERS = [
    "出典",
    "引用",
    "参照",
    "監修",
    "著者",
    "執筆",
    "公開日",
    "更新日",
    "調査",
    "データ",
    "研究",
    "弁護士",
    "公式",
    "公表",
    "専門家",
    "大学",
    "政府",
    "省",
    "庁",
]

SUBJECTIVE_MARKERS = [
    "思う",
    "感じる",
    "個人的",
    "レビュー",
    "感想",
    "すごい",
    "やってみた",
    "使ってみた",
    "と思います",
]

ARTICLE_TYPE_PATTERNS = {
    "definition": ["とは", "定義", "意味", "概要", "基本"],
    "comparison": ["比較", "違い", "vs", "メリット", "デメリット", "選び方"],
    "howto": ["方法", "やり方", "手順", "ステップ", "始め方", "使い方", "求め方", "解き方"],
    "regulation": ["法律", "規制", "制度", "施行", "改正", "ガイドライン"],
    "recommendation": ["おすすめ", "ランキング", "用途別", "選び方", "比較表"],
}

ARTICLE_TYPE_LABELS = {
    "definition": "定義系",
    "comparison": "比較系",
    "howto": "HowTo系",
    "regulation": "法律・規制系",
    "recommendation": "おすすめ系",
    "general": "一般解説系",
}

CONTENT_PROFILES: dict[str, list[str]] = {
    "literature": ["小説", "文学", "作品", "著者", "作者", "国語", "教科書", "あらすじ", "主題", "登場人物", "読書感想文"],
    "math": ["数学", "解き方", "求め方", "公式", "積分", "方程式", "証明", "回転体", "x軸", "y軸"],
    "product": ["商品", "製品", "レビュー", "比較", "スペック", "価格", "おすすめ", "人気", "選び方"],
    "restaurant": ["ランチ", "ディナー", "レストラン", "カフェ", "食べログ", "Retty", "アクセス", "メニュー", "予約"],
    "travel": ["旅行", "観光", "アクセス", "見どころ", "モデルコース", "ホテル", "所要時間"],
    "finance": ["NISA", "投資", "証券", "株", "資産運用", "手数料", "利回り"],
    "regulation": ["法律", "規制", "制度", "施行", "改正", "ガイドライン", "省", "庁", "公的"],
}

IDEAL_STRUCTURES = {
    "definition": ["結論", "定義", "背景", "具体例", "よくある質問"],
    "comparison": ["結論", "比較表", "項目別比較", "向いている人", "まとめ"],
    "howto": ["結論", "手順一覧", "各ステップ詳細", "注意点", "まとめ"],
    "regulation": ["結論", "概要", "現状", "今後", "海外比較", "まとめ"],
    "recommendation": ["結論", "用途別分類", "各候補の短い紹介", "選び方", "まとめ"],
    "general": ["結論", "要点整理", "詳細", "補足", "まとめ"],
}


@dataclass
class SourceContent:
    url: str | None
    title: str
    text: str
    headings: list[str]
    list_items: list[str]
    table_count: int
    image_count: int
    links: list[str]
    raw_html: str | None = None


@dataclass
class DimensionResult:
    score: int
    max_score: int
    note: str


@dataclass
class RewriteBubble:
    anchor: str
    selector: str
    label: str
    headline: str
    why: str
    replacement: str


@dataclass
class RewritePlan:
    article_type: str
    summary: str
    bubbles: list[RewriteBubble] = field(default_factory=list)
    page_rewrite: list[str] = field(default_factory=list)
    internal_scores: dict[str, int] = field(default_factory=dict)
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def normalize_text(text: str) -> str:
    text = unescape(text or "")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\u3000", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def split_paragraphs(text: str) -> list[str]:
    text = normalize_text(text)
    if not text:
        return []
    chunks = re.split(r"\n\s*\n", text)
    paragraphs: list[str] = []
    for chunk in chunks:
        lines = [line.strip() for line in chunk.splitlines() if line.strip()]
        if lines:
            paragraphs.append(" ".join(lines))
    return paragraphs


def split_sentences(text: str) -> list[str]:
    text = normalize_text(text)
    if not text:
        return []
    parts = re.split(r"(?<=[。！？!?])\s+|\n+", text)
    return [part.strip() for part in parts if part.strip()]


def safe_divide(numerator: float, denominator: float) -> float:
    if not denominator:
        return 0.0
    return numerator / denominator


def clamp(value: float, minimum: int, maximum: int) -> int:
    return int(max(minimum, min(maximum, round(value))))


def safe_excerpt(text: str, limit: int = 120) -> str:
    text = normalize_text(text)
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


def dedupe_keep_order(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        key = normalize_text(item)
        if key and key not in seen:
            seen.add(key)
            result.append(key)
    return result


def tokenize_keywords(text: str) -> list[str]:
    tokens = re.findall(r"[A-Za-z0-9]+|[一-龥ぁ-んァ-ヶー]{2,}", normalize_text(text).lower())
    return [token for token in tokens if token not in STOPWORDS and len(token) > 1]


def ratio_keywords_in_text(keywords: list[str], text: str) -> float:
    if not keywords:
        return 0.0
    haystack = normalize_text(text).lower()
    matched = sum(1 for keyword in keywords if keyword in haystack)
    return safe_divide(matched, len(keywords))


def is_probable_url(value: str) -> bool:
    if not value:
        return False
    parsed = urlparse(value.strip())
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def fetch_url(url: str, timeout: int = 20) -> tuple[str, str]:
    user_agents = [
        (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36"
        ),
        (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) "
            "AppleWebKit/605.1.15 (KHTML, like Gecko) "
            "Version/17.4 Mobile/15E148 Safari/604.1"
        ),
    ]
    contexts = [ssl.create_default_context(), ssl._create_unverified_context()]
    last_error: Exception | None = None

    for user_agent in user_agents:
        for context in contexts:
            request = Request(
                url,
                headers={
                    "User-Agent": user_agent,
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                    "Accept-Language": "ja,en-US;q=0.9,en;q=0.8",
                    "Cache-Control": "no-cache",
                    "Pragma": "no-cache",
                    "Upgrade-Insecure-Requests": "1",
                },
            )
            try:
                with urlopen(request, timeout=timeout, context=context) as response:
                    charset = response.headers.get_content_charset() or "utf-8"
                    raw = response.read()
                    html = raw.decode(charset, errors="replace")
                    final_url = response.geturl()
                if html.strip():
                    return html, final_url
            except (HTTPError, URLError, TimeoutError, ssl.SSLError) as error:
                last_error = error
                continue

    if last_error is None:
        raise URLError("empty response")
    raise last_error


def describe_fetch_error(error: Exception) -> str:
    if isinstance(error, HTTPError):
        return f"HTTP {error.code} {error.reason}"
    if isinstance(error, URLError):
        reason = getattr(error, "reason", None)
        if reason:
            return str(reason)
        return str(error)
    if isinstance(error, TimeoutError):
        return "timed out"
    if isinstance(error, ssl.SSLError):
        return f"SSL error: {error}"
    return str(error)


def extract_from_html(raw_html: str) -> tuple[str, str, list[str], list[str], int, int, list[str]]:
    clean_title = ""
    text = ""
    headings: list[str] = []
    list_items: list[str] = []
    table_count = 0
    image_count = 0
    links: list[str] = []

    if BeautifulSoup is None:
        text = normalize_text(re.sub(r"<[^>]+>", " ", raw_html))
        return clean_title, text, headings, list_items, table_count, image_count, links

    soup = BeautifulSoup(raw_html, "html.parser")
    if soup.title:
        clean_title = normalize_text(soup.title.get_text(" ", strip=True))

    extraction_root: Tag | BeautifulSoup = soup
    if Document is not None:
        try:
            summary_html = Document(raw_html).summary(html_partial=True)
            summary_soup = BeautifulSoup(summary_html, "html.parser")
            if summary_soup.get_text(" ", strip=True):
                extraction_root = summary_soup
        except Exception:
            extraction_root = soup
    else:
        for candidate in (soup.select_one("article"), soup.select_one("main"), soup.body):
            if candidate is not None:
                extraction_root = candidate
                break

    for tag in extraction_root.select("script, style, noscript, template"):
        tag.decompose()

    paragraphs = [
        normalize_text(tag.get_text(" ", strip=True))
        for tag in extraction_root.select("p")
        if normalize_text(tag.get_text(" ", strip=True))
    ]
    if not paragraphs:
        paragraphs = [normalize_text(extraction_root.get_text("\n", strip=True))]
    text = "\n\n".join(paragraphs)

    headings = dedupe_keep_order(
        [
            normalize_text(tag.get_text(" ", strip=True))
            for tag in extraction_root.select("h1, h2, h3")
            if normalize_text(tag.get_text(" ", strip=True))
        ]
    )
    list_items = dedupe_keep_order(
        [
            normalize_text(tag.get_text(" ", strip=True))
            for tag in extraction_root.select("li")
            if normalize_text(tag.get_text(" ", strip=True))
        ]
    )
    table_count = len(extraction_root.select("table"))
    image_count = len(extraction_root.select("img"))
    links = dedupe_keep_order(
        [
            normalize_text(tag.get("href", ""))
            for tag in extraction_root.select("a[href]")
            if normalize_text(tag.get("href", ""))
        ]
    )
    return clean_title, normalize_text(text), headings, list_items, table_count, image_count, links


def build_source_content(
    url: str | None = None,
    title: str | None = None,
    text: str | None = None,
    raw_html: str | None = None,
) -> SourceContent:
    if raw_html:
        html_title, html_text, headings, list_items, table_count, image_count, links = extract_from_html(raw_html)
        return SourceContent(
            url=url,
            title=normalize_text(title or html_title),
            text=normalize_text(text or html_text),
            headings=headings,
            list_items=list_items,
            table_count=table_count,
            image_count=image_count,
            links=links,
            raw_html=raw_html,
        )

    paragraphs = split_paragraphs(text or "")
    heading_candidates = [
        paragraph
        for paragraph in paragraphs[:10]
        if len(paragraph) <= 64 and re.search(r"(とは|比較|方法|手順|概要|まとめ|ポイント|FAQ|よくある質問)", paragraph)
    ]
    return SourceContent(
        url=url,
        title=normalize_text(title or ""),
        text=normalize_text(text or ""),
        headings=dedupe_keep_order(heading_candidates),
        list_items=[],
        table_count=0,
        image_count=0,
        links=[],
        raw_html=None,
    )


def detect_article_type(source: SourceContent, query: str | None) -> str:
    corpus = " ".join([source.title, query or "", " ".join(source.headings[:10]), source.text[:3000]]).lower()
    best_type = "general"
    best_score = 0
    for article_type, patterns in ARTICLE_TYPE_PATTERNS.items():
        score = sum(1 for pattern in patterns if pattern.lower() in corpus)
        if score > best_score:
            best_score = score
            best_type = article_type
    return best_type if best_score >= 2 else "general"


def evaluate_dimensions(source: SourceContent, query: str | None) -> dict[str, DimensionResult]:
    paragraphs = split_paragraphs(source.text)
    sentences = split_sentences(source.text)
    intro_text = " ".join(paragraphs[:2])[:320]
    title_text = source.title or ""
    heading_text = " ".join(source.headings[:8])
    query_keywords = tokenize_keywords(query or "")
    title_keywords = tokenize_keywords(title_text)
    title_info_score, title_info_signals = title_information_score(title_text, query)
    title_boosters = title_booster_hits(title_text)
    title_length = len(title_text)

    if query_keywords:
        title_ratio = ratio_keywords_in_text(query_keywords, title_text)
        heading_ratio = ratio_keywords_in_text(query_keywords, heading_text)
        intro_ratio = ratio_keywords_in_text(query_keywords, intro_text)
        body_ratio = ratio_keywords_in_text(query_keywords, source.text[:2500])
        query_score = clamp(
            title_ratio * 7
            + heading_ratio * 4
            + intro_ratio * 3
            + body_ratio * 2
            + title_info_score,
            0,
            MAX_SCORES["query_match"],
        )
        query_note = (
            f"タイトル一致 {title_ratio:.0%} / 見出し一致 {heading_ratio:.0%} / "
            f"冒頭一致 {intro_ratio:.0%} / タイトル長 {title_length} 文字。"
            f" クエリに対してどれだけ直接答えているかと、タイトルに十分な情報があるかを見ています。"
        )
    else:
        title_body_ratio = ratio_keywords_in_text(title_keywords, source.text[:2500]) if title_keywords else 0.0
        heading_body_ratio = ratio_keywords_in_text(title_keywords, heading_text) if title_keywords else 0.0
        query_score = clamp(title_body_ratio * 10 + heading_body_ratio * 6 + title_info_score, 0, MAX_SCORES["query_match"])
        query_note = (
            "クエリ未指定のため、タイトルと本文の整合性で代替評価しています。"
            f"タイトル語の本文反映 {title_body_ratio:.0%} / 見出し反映 {heading_body_ratio:.0%} / "
            f"タイトル情報量 {', '.join(title_info_signals[:2]) if title_info_signals else '弱め'}。"
        )

    intro_markers = sum(1 for marker in ANSWER_FIRST_MARKERS if marker.lower() in intro_text.lower())
    intro_sentence_count = max(1, len(split_sentences(intro_text)))
    intro_has_numbers = bool(re.search(r"\d", intro_text))
    intro_has_summary_list = any(marker in intro_text for marker in ["3つ", "一覧", "要点", "ポイント"])
    answer_score = 0
    if intro_text:
        answer_score += 8 if len(intro_text) <= 260 else 4
        answer_score += min(6, intro_markers * 2)
        answer_score += 4 if intro_sentence_count <= 4 else 2
        answer_score += 2 if intro_has_numbers else 0
        answer_score += 2 if intro_has_summary_list else 0
    answer_score = clamp(answer_score, 0, MAX_SCORES["answer_first"])
    answer_note = (
        f"冒頭 {len(intro_text)} 文字 / 結論マーカー {intro_markers} 個 / "
        f"冒頭文数 {intro_sentence_count}。冒頭だけで要点が分かり、目次や要約の役割もあるほど高くなります。"
    )

    heading_count = len(source.headings)
    list_count = len(source.list_items)
    avg_paragraph_length = safe_divide(sum(len(p) for p in paragraphs), len(paragraphs))
    has_structure_markers = any(marker.lower() in (heading_text + " " + source.text[:1500]).lower() for marker in STRUCTURE_MARKERS)
    title_structure_bonus = 2 if len(title_boosters) >= 2 or title_length >= 28 else 0
    visual_only_penalty = 2 if ((source.image_count >= 3 and len(source.text[:2200]) < 1100) or has_figure_reference_dependency(source)) else 0
    structure_score = clamp(
        min(10, heading_count * 3)
        + min(8, list_count * 0.8)
        + min(4, source.table_count * 2)
        + (3 if has_structure_markers else 0),
        0,
        MAX_SCORES["structure"],
    )
    structure_score = clamp(
        structure_score + title_structure_bonus - visual_only_penalty,
        0,
        MAX_SCORES["structure"],
    )
    structure_note = (
        f"見出し {heading_count} 個 / 箇条書き {list_count} 件 / 表 {source.table_count} 個 / "
        f"平均段落長 {avg_paragraph_length:.0f} 文字 / 画像 {source.image_count} 枚。"
        " 情報の区切りが多く、図だけでなく本文でも要点を説明しているほど抽出しやすくなります。"
    )

    avg_sentence_length = safe_divide(sum(len(s) for s in sentences), len(sentences))
    subjective_count = sum(1 for marker in SUBJECTIVE_MARKERS if marker in source.text[:2500])
    extractor_word_count = sum(1 for marker in title_boosters if marker in title_text)
    paragraph_penalty = 3 if avg_paragraph_length > 180 else 0
    reusability_score = clamp(
        8
        + (3 if avg_sentence_length <= 55 else 0)
        + (2 if avg_paragraph_length <= 120 else 0)
        + (2 if list_count >= 3 else 0)
        + min(2, extractor_word_count)
        - subjective_count
        - paragraph_penalty,
        0,
        MAX_SCORES["reusability"],
    )
    reusability_note = (
        f"平均文長 {avg_sentence_length:.0f} 文字 / 主観マーカー {subjective_count} 件 / "
        f"平均段落長 {avg_paragraph_length:.0f} 文字。短文・短段落・定型表現に加えて、"
        "『おすすめ』『比較』のような意図が分かる語があるほど再利用されやすいです。"
    )

    trust_hits = sum(1 for marker in TRUST_MARKERS if marker in (source.title + "\n" + source.text[:2500]))
    authority_hits = sum(1 for marker in AUTHORITY_MARKERS if marker in (source.title + "\n" + source.text[:2500]))
    has_author_like, has_date, has_reference_links = has_existing_trust_signals(source)
    domain_bonus = 0
    if source.url:
        hostname = (urlparse(source.url).hostname or "").lower()
        if hostname.endswith(".go.jp") or hostname.endswith(".lg.jp") or hostname.endswith(".ac.jp"):
            domain_bonus = 2
        if any(marker in hostname for marker in ["official", "gov", "ac.jp", "or.jp", "co.jp"]):
            domain_bonus += 1
    trust_score = clamp(
        min(4, trust_hits)
        + min(2, authority_hits)
        + (2 if has_date else 0)
        + (2 if has_author_like else 0)
        + (2 if has_reference_links else 0)
        + domain_bonus,
        0,
        MAX_SCORES["trust"],
    )
    trust_note = (
        f"信頼マーカー {trust_hits} 件 / 日付 {'あり' if has_date else 'なし'} / "
        f"著者表示 {'あり' if has_author_like else 'なし'} / 参照リンク {len(source.links)} 件 / "
        f"権威マーカー {authority_hits} 件。"
    )

    extract_patterns = ["とは", "比較", "手順", "ステップ", "一覧", "用途別", "FAQ", "要点", "ポイント", "おすすめ", "人気"]
    extract_hits = sum(1 for marker in extract_patterns if marker.lower() in (heading_text + " " + source.text[:2000]).lower())
    has_numbers = bool(re.search(r"\d", source.text[:2500]))
    extract_score = clamp(
        min(6, extract_hits)
        + (2 if has_numbers else 0)
        + (2 if source.table_count or list_count >= 4 else 0)
        + (1 if len(title_boosters) >= 2 else 0),
        0,
        MAX_SCORES["extract_value"],
    )
    extract_note = (
        f"抽出型マーカー {extract_hits} 件 / 数字 {'あり' if has_numbers else 'なし'} / "
        f"箇条書き・表 {'あり' if (source.table_count or list_count >= 4) else 'なし'} / "
        f"タイトル誘引語 {len(title_boosters)} 件。"
    )

    return {
        "query_match": DimensionResult(query_score, MAX_SCORES["query_match"], query_note),
        "answer_first": DimensionResult(answer_score, MAX_SCORES["answer_first"], answer_note),
        "structure": DimensionResult(structure_score, MAX_SCORES["structure"], structure_note),
        "reusability": DimensionResult(reusability_score, MAX_SCORES["reusability"], reusability_note),
        "trust": DimensionResult(trust_score, MAX_SCORES["trust"], trust_note),
        "extract_value": DimensionResult(extract_score, MAX_SCORES["extract_value"], extract_note),
    }


def topic_candidates(text: str) -> list[str]:
    text = normalize_text(text)
    if not text:
        return []
    title = re.split(r"\s*[|｜]\s*", text)[0]
    title = re.sub(r"\s*[-–—]\s*[^-–—]+$", "", title)
    title = re.sub(r"(株式会社|有限会社|Inc\.?|Corp\.?|Company)$", "", title, flags=re.IGNORECASE).strip()
    title = re.sub(r"\s+", " ", title).strip(" |｜-")
    parts = re.split(r"[|｜/・\-]", title)
    candidates = [normalize_text(part) for part in parts if 4 <= len(normalize_text(part)) <= 32]
    if title:
        candidates.insert(0, title)
    return dedupe_keep_order(candidates)


def best_topic_label(source: SourceContent, query: str | None) -> str:
    if query:
        query = normalize_text(query)
        query = re.sub(r"^(今回は[、,\s]*)", "", query)
        query = re.sub(r"(について|とは|を解説します|を説明します)$", "", query)
        query = query.replace("…", "").strip(" 。、")
        return query
    for candidate in topic_candidates(source.title):
        if 5 <= len(candidate) <= 28:
            return candidate
    paragraphs = split_paragraphs(source.text)
    if paragraphs:
        return safe_excerpt(paragraphs[0], 28)
    return "このテーマ"


def detect_content_profile(source: SourceContent, query: str | None) -> str:
    corpus = normalize_text("\n".join([query or "", source.title, " ".join(source.headings[:10]), source.text[:3500]])).lower()
    best_profile = "general"
    best_score = 0
    for profile, markers in CONTENT_PROFILES.items():
        score = sum(1 for marker in markers if marker.lower() in corpus)
        if score > best_score:
            best_score = score
            best_profile = profile
    return best_profile if best_score >= 2 else "general"


def extract_contextual_terms(source: SourceContent, query: str | None, limit: int = 4) -> list[str]:
    corpus_parts = [query or "", source.title, " ".join(source.headings[:8]), " ".join(source.list_items[:10]), source.text[:1200]]
    corpus = normalize_text("\n".join(corpus_parts))
    preferred_terms = [
        "著者", "作者", "あらすじ", "主題", "登場人物", "教科書",
        "公式", "解き方", "考え方", "例題", "注意点",
        "比較", "違い", "選び方", "人気", "おすすめ",
        "概要", "影響", "今後", "使い方", "手順",
        "アクセス", "見どころ", "メニュー", "予約",
    ]
    hits = [term for term in preferred_terms if term in corpus]
    return dedupe_keep_order(hits)[:limit]


def title_booster_hits(title: str) -> list[str]:
    lowered = normalize_text(title).lower()
    return [word for word in TITLE_BOOSTER_WORDS if word.lower() in lowered]


def title_information_score(title: str, query: str | None) -> tuple[float, list[str]]:
    title = normalize_text(title)
    signals: list[str] = []
    if not title:
        return 0.0, signals

    score = 0.0
    title_length = len(title)
    if 22 <= title_length <= 70:
        score += 2.0
        signals.append(f"タイトル長 {title_length} 文字")
    elif 16 <= title_length <= 90:
        score += 1.0
    elif title_length >= 10:
        score += 0.5

    delimiters = sum(title.count(marker) for marker in ["｜", "|", "：", ":", "、", "・", "／", "/"])
    if delimiters:
        score += min(2.0, delimiters * 0.5)
        signals.append("タイトル内で論点を分けている")

    boosters = title_booster_hits(title)
    if boosters:
        score += min(2.5, len(boosters) * 0.8)
        signals.append("拾われやすい語を含む")

    if query:
        query_ratio = ratio_keywords_in_text(tokenize_keywords(query), title)
        if query_ratio >= 0.5:
            score += 2.5
            signals.append("クエリ語をタイトルに多く含む")
        elif query_ratio > 0:
            score += 1.2

    return score, signals


def suggested_title_boosters(article_type: str, query: str | None, source: SourceContent) -> list[str]:
    topic = best_topic_label(source, query)
    profile = detect_content_profile(source, query)
    suggestions: list[str] = []
    if profile == "literature":
        suggestions.extend(["著者", "あらすじ", "主題", "登場人物", "教科書"])
    elif article_type == "comparison":
        suggestions.extend(["比較", "違い", "選び方", "向いている人"])
    elif article_type == "recommendation":
        suggestions.extend(["おすすめ", "人気", "用途別", "選び方"])
    elif article_type == "howto":
        suggestions.extend(["やり方", "手順", "注意点", "初心者"])
        if re.search(r"(数学|解き方|求め方|公式|積分|方程式|証明)", topic):
            suggestions = ["解き方", "考え方", "公式", "例題", "注意点"]
    elif article_type == "regulation":
        suggestions.extend(["結論", "概要", "影響", "今後"])
    else:
        suggestions.extend(extract_contextual_terms(source, query) or ["要点", "ポイント", "注意点"])

    if query and "おすすめ" not in normalize_text(query) and article_type in {"recommendation", "comparison", "general"}:
        suggestions.append("おすすめ")
    if query and "人気" not in normalize_text(query) and article_type in {"recommendation", "general"}:
        suggestions.append("人気")
    if topic and "比較" not in suggestions and article_type in {"comparison", "recommendation"}:
        suggestions.append("比較")
    return dedupe_keep_order(suggestions)[:5]


def ideal_structure_for(article_type: str) -> list[str]:
    return IDEAL_STRUCTURES.get(article_type, IDEAL_STRUCTURES["general"])


def has_preface_or_toc(source: SourceContent) -> bool:
    intro_zone = normalize_text(source.title + "\n" + source.text[:1200] + "\n" + " ".join(source.headings[:8]) + "\n" + " ".join(source.list_items[:12]))
    if re.search(r"(この記事で分かること|この記事の要点|この記事の結論|先に結論|目次|contents|要約|ポイント|まとめ)", intro_zone, flags=re.IGNORECASE):
        return True
    if len(source.headings) >= 4:
        return True
    if source.raw_html and re.search(r"(目次|contents|toc|この記事で分かること)", source.raw_html, flags=re.IGNORECASE):
        return True
    return False


def has_existing_trust_signals(source: SourceContent) -> tuple[bool, bool, bool]:
    trust_zone = normalize_text(
        source.title
        + "\n"
        + source.text[:3500]
        + "\n"
        + " ".join(source.headings[:12])
        + "\n"
        + " ".join(source.list_items[:20])
    )
    raw_html = source.raw_html or ""
    has_author_like = bool(
        re.search(r"(著者|監修|執筆|編集|提供|取材|author|reviewed by|監修者)", trust_zone, flags=re.IGNORECASE)
        or re.search(r"(author|reviewedBy|creator|byline)", raw_html, flags=re.IGNORECASE)
    )
    has_date_like = bool(
        re.search(r"(20\d{2}|19\d{2})[年/\-.]\d{1,2}", trust_zone)
        or re.search(r"(datePublished|dateModified|更新日|公開日)", raw_html, flags=re.IGNORECASE)
    )
    has_reference_like = bool(
        re.search(r"(出典|引用|参照|参考文献|原典|一次情報)", trust_zone)
        or len(source.links) >= 3
    )
    return has_author_like, has_date_like, has_reference_like


def has_summary_emphasis(source: SourceContent) -> bool:
    tail = normalize_text("\n".join(split_paragraphs(source.text)[-3:]) + "\n" + " ".join(source.headings[-3:]))
    return bool(re.search(r"(ここが大切|重要ポイント|覚えておきたい|押さえておきたい|注意点|まとめ)", tail))


def summary_like_block(source: SourceContent) -> str:
    paragraphs = split_paragraphs(source.text)
    if not paragraphs:
        return ""
    summary_candidates = paragraphs[-4:]
    for paragraph in reversed(summary_candidates):
        if len(paragraph) >= 28:
            return paragraph
    return paragraphs[-1]


def concise_summary_snippet(text: str, limit: int = 90) -> str:
    cleaned = normalize_text(text)
    if len(cleaned) <= limit:
        return cleaned
    clipped = cleaned[:limit].rstrip("、。,．・ ")
    return clipped + "。"


def tail_key_sentences(source: SourceContent, limit: int = 2) -> list[str]:
    tail_text = "\n".join(split_paragraphs(source.text)[-4:])
    sentences = [sentence for sentence in split_sentences(tail_text) if 18 <= len(sentence) <= 120]
    return sentences[:limit]


def summary_emphasis_lines(article_type: str, query: str | None, source: SourceContent) -> list[str]:
    topic = best_topic_label(source, query)
    profile = detect_content_profile(source, query)
    if profile == "literature":
        return [
            "ここは絶対に覚えておきましょう: 作品紹介では『著者』『あらすじ』『主題』の3点が最も大切です。",
            "重要ポイント: 国語の教科書掲載や授業で押さえる観点があれば最後に明示してください。",
            "読み取りの軸: 登場人物、表現の特徴、読後に残る主題を短くまとめると伝わりやすくなります。",
        ]
    if article_type == "comparison":
        return [
            "ここが大切: 比較するときは『何が違うか』だけでなく、『どんな人に向くか』まで一緒に示すこと。",
            "先に覚えたいポイント: 価格、使い方、向いている人、選ぶ基準を同じ順番で並べると違いが伝わりやすくなります。",
            "最後にひと言: 迷ったら、用途に合うものを先に選び、細かい違いはそのあとで確認してください。",
        ]
    if article_type == "howto":
        if re.search(r"(数学|解き方|求め方|公式|積分|方程式|証明|回転体)", topic):
            return [
                "ここは絶対に覚えておきましょう: 回転体の体積は『回転軸』『半径』『積分区間』の3点を先に確認すると解きやすくなります。",
                "重要ポイント: x軸まわりなら縦の長さ、y軸まわりなら横の長さを半径として式にします。",
                "よく間違える点: 半径を x で表すのか y で表すのかを取り違えないこと。",
            ]
        return [
            f"ここは絶対に覚えておきましょう: {topic}は最初に全体の手順を確認してから細かい注意点を見ると迷いにくくなります。",
            "重要ポイント: 手順、注意点、失敗しやすい点をセットで書くと、最後のまとめとして再利用されやすくなります。",
            "よく間違える点: 途中の条件や前提を読み飛ばしたまま進めないこと。",
        ]
    if article_type == "regulation":
        return [
            f"ここが大切: {topic}は『今のルール』『誰に影響するか』『今後どう変わるか』の3点を最後にまとめると理解しやすくなります。",
            "先に覚えたいポイント: 実務で影響が大きい論点から順に書くと、AIが短く要約しやすくなります。",
            "参照の置き方: まとめの直下に公的資料や一次情報を置くと信頼性も伝わります。",
        ]
    if article_type == "recommendation":
        return [
            f"ここが大切: {topic}は『おすすめ候補』『人気な理由』『向いている人』を最後にまとめると選びやすくなります。",
            "先に覚えたいポイント: 用途別に候補を分けて、迷った人向けの一押しもひと言で書いてください。",
            "最後にひと言: 選び方と注意点まで一緒に入れると、比較しやすいまとめになります。",
        ]
    return [
        f"ここが大切: {topic}は最後に結論と重要ポイントを短くまとめると、引用されやすい形になります。",
        "先に覚えたいポイント: 読者が持ち帰るべき要点を2〜3個に絞って書いてください。",
        "最後にひと言: 次に何を見ればよいかまで示すと、まとめの価値が上がります。",
    ]


def has_figure_reference_dependency(source: SourceContent) -> bool:
    text_zone = normalize_text(source.text[:3500] + "\n" + " ".join(source.headings[:10]))
    return bool(
        re.search(
            r"(図\d+|下図|上図|次の図|図の通り|図を見ると|図を見れば|図からわかる|グラフを見ると|表を見ると|図で示す)",
            text_zone,
            flags=re.IGNORECASE,
        )
    )


def build_intro_lead_block(source: SourceContent, query: str | None, article_type: str) -> str:
    topic = best_topic_label(source, query)
    if article_type == "comparison":
        return (
            f"この記事では、{topic}の違い、選び方、向いている人を先に整理します。\n"
            "まず結論を短く押さえ、そのあとに比較表と候補ごとの特徴を見れば判断しやすくなります。"
        )
    if article_type == "howto":
        return (
            f"この記事では、{topic}の進め方を最初に3ステップで整理します。\n"
            "先に全体像を把握してから、各手順の注意点だけを押さえれば迷いにくくなります。"
        )
    if article_type == "regulation":
        return (
            f"この記事では、{topic}について『今どうなっているか』『誰に影響するか』『今後どう変わるか』を先に整理します。\n"
            "背景よりも先に結論と影響範囲を確認できるように構成しています。"
        )
    if article_type == "recommendation":
        return (
            f"この記事では、{topic}について用途別のおすすめ候補と選び方を先に整理します。\n"
            "最初に『どんな人に何が向くか』を把握してから詳細を見ると選びやすくなります。"
        )
    return (
        f"この記事では、{topic}について先に結論と要点を整理し、そのあとに背景と補足を説明します。\n"
        "まず全体像を短くつかみたい人向けに、最初に重要ポイントをまとめています。"
    )


def build_toc_block(article_type: str) -> str:
    sections = ideal_structure_for(article_type)
    lines = ["目次"]
    lines.extend(f"{index}. {section}" for index, section in enumerate(sections, start=1))
    return "\n".join(lines)


def has_low_text_volume(source: SourceContent) -> bool:
    paragraphs = split_paragraphs(source.text)
    return len(source.text) < 1200 or len(paragraphs) < 5


def text_volume_hint(article_type: str, query: str | None, source: SourceContent) -> str:
    topic = best_topic_label(source, query)
    if article_type == "comparison":
        return (
            f"{topic}については、少なくとも次の情報を本文で足してください。\n"
            "比較軸: \n候補ごとの違い: \n人気な理由: \n向いている人: \n選ぶときの注意点: "
        )
    if article_type == "howto":
        return (
            f"{topic}については、少なくとも次の情報を本文で足してください。\n"
            "手順の全体像: \n各ステップの注意点: \n失敗しやすい点: \nよくある疑問: "
        )
    if article_type == "regulation":
        return (
            f"{topic}については、少なくとも次の情報を本文で足してください。\n"
            "現状: \n対象者: \n影響: \n今後の見通し: \n参照すべき公的資料: "
        )
    if article_type == "recommendation":
        return (
            f"{topic}については、少なくとも次の情報を本文で足してください。\n"
            "おすすめ候補: \n人気な理由: \n用途別の違い: \n選び方: \n向いている人: "
        )
    return (
        f"{topic}については、少なくとも次の情報を本文で足してください。\n"
        "結論: \n重要ポイント: \n理由: \n具体例: \n補足: "
    )


def rewrite_title_example(source: SourceContent, query: str | None, article_type: str) -> str:
    topic = best_topic_label(source, query)
    profile = detect_content_profile(source, query)
    boosters = [word for word in suggested_title_boosters(article_type, query, source) if word not in {"結論", "要点", "ポイント"}]
    contextual_terms = extract_contextual_terms(source, query)
    chosen_terms = dedupe_keep_order(contextual_terms + boosters)[:4]
    if profile == "literature":
        author_match = re.search(r"(著者|作者)[：:\s]*([^\n、。]{2,20})", source.text[:1200])
        author_name = author_match.group(2).strip() if author_match else None
        tail = "・".join(dedupe_keep_order((["著者"] if author_name else []) + ["あらすじ", "主題", "登場人物", "教科書"])[:4])
        if author_name:
            return f"{topic}｜{author_name}・{tail}"
        return f"{topic}｜{tail}"
    if article_type == "comparison":
        return f"{topic}比較｜違い・選び方・向いている人・おすすめの判断ポイントまで分かる"
    if article_type == "howto":
        if re.search(r"(数学|解き方|求め方|公式|積分|方程式|証明)", topic):
            return f"{topic}｜公式・解き方・考え方・例題・つまずきやすい点まで分かる"
        return f"{topic}のやり方｜最初にやること・手順・注意点・失敗しやすい点まで分かる"
    if article_type == "regulation":
        return f"{topic}｜結論・概要・現状・今後の影響・実務で見るポイントまで整理"
    if article_type == "recommendation":
        return f"{topic}｜おすすめ・人気候補・選び方・用途別の違いまでまとめて分かる"
    booster_text = "・".join(chosen_terms or ["要点", "補足", "注意点"])
    return f"{topic}｜{booster_text}まで分かる"


def rewrite_intro_example(source: SourceContent, query: str | None, article_type: str) -> str:
    topic = best_topic_label(source, query)
    if article_type == "comparison":
        return (
            f"結論、{topic}は『何が違うか』『どれが人気か』『誰に向くか』を先に見ると判断しやすいです。"
            "最初に比較の結論を短く示し、そのあとに候補ごとの強みと向いている人を整理します。"
        )
    if article_type == "howto":
        if re.search(r"(数学|解き方|求め方|公式|積分|方程式|証明|回転体)", topic):
            return (
                f"結論、{topic}は『どの軸のまわりに回すか』『半径を何で表すか』『積分区間をどう置くか』の3点を先に確認すると解きやすくなります。"
                "x軸まわりなら縦の長さ、y軸まわりなら横の長さを半径として考えると式を立てやすくなります。"
            )
        return (
            f"結論、{topic}は大きく3ステップで進めると迷いません。"
            "最初に全体手順を確認し、次に各ステップの注意点と失敗しやすい点を押さえると理解しやすくなります。"
        )
    if article_type == "regulation":
        return (
            f"結論、{topic}は『今どうなっているか』『いつ変わるか』『誰に影響するか』を先に押さえると理解しやすいです。"
            "背景説明より前に、この3点と根拠になる公的資料を短く整理します。"
        )
    if article_type == "recommendation":
        return (
            f"結論、{topic}は用途別に分けて人気候補を先に示すと選びやすいです。"
            "まず『どの用途にどれがおすすめか』を一言でまとめ、そのあとに候補ごとの特徴を短く紹介します。"
        )
    return (
        f"結論、{topic}は最初に答えと重要ポイントを押さえると理解しやすくなります。"
        "冒頭の2文だけで、何が分かるかと読む価値が伝わる形にしておくと拾われやすくなります。"
    )


def rewrite_structure_example(source: SourceContent, query: str | None, article_type: str) -> str:
    lead = build_intro_lead_block(source, query, article_type)
    toc = build_toc_block(article_type)
    sections = ideal_structure_for(article_type)
    section_lines = [f"H2: {section}" for section in sections]
    return (
        f"{lead}\n\n"
        f"{toc}\n\n"
        + "\n".join(section_lines)
        + "\n\n各H2の直下に『結論 / 要点 / 覚えておきたいこと』の短い箇条書きを1つ置く。"
    )


def rewrite_reusability_example(source: SourceContent, query: str | None, article_type: str) -> str:
    topic = best_topic_label(source, query)
    if article_type == "comparison":
        return (
            f"{topic}の各候補は、次の型でそろえてください。\n"
            "対象: \n人気理由: \n強み: \n弱み: \n向いている人: \n先に押さえるポイント: "
        )
    if article_type == "regulation":
        return (
            "各論点は、次の型でそろえてください。\n"
            "概要: \n背景: \n影響: \n今後: \n先に押さえるポイント: "
        )
    if article_type == "howto":
        return (
            "各手順は、次の型でそろえてください。\n"
            "何をするか: \n注意点: \n失敗しやすい点: \n先に押さえるポイント: "
        )
    return (
        "各段落は次の型でそろえてください。\n"
        "結論: \n理由: \n補足: \n先に押さえるポイント: "
    )


def rewrite_trust_example(source: SourceContent) -> str:
    source_name = ""
    if source.url:
        source_name = (urlparse(source.url).hostname or "").replace("www.", "")
    source_name = source_name or "参照元名"
    return (
        "記事冒頭か末尾に次を追加してください。\n"
        "公開日: 2026-04-19 / 最終更新日: 2026-04-19\n"
        "執筆: 編集部名または著者名\n"
        f"参照: {source_name} / 公的資料 / 原典リンク\n"
        "ブランド名・製品名・制度名を扱う箇所では、公式ページまたは一次資料を優先して明記"
    )


def rewrite_extract_example(article_type: str, query: str | None, source: SourceContent) -> str:
    topic = best_topic_label(source, query)
    profile = detect_content_profile(source, query)
    current_summary = summary_like_block(source)
    current_hint = concise_summary_snippet(current_summary) if current_summary else ""
    tail_sentences = tail_key_sentences(source, 2)
    extracted_lines = [f"押さえたい内容: {sentence}" for sentence in tail_sentences]
    if article_type == "comparison":
        current_line = f"補足: {current_hint}\n" if current_hint else ""
        extracted_block = ("\n".join(extracted_lines) + "\n") if extracted_lines else ""
        return (
            "まとめ\n"
            f"{current_line}"
            f"{extracted_block}"
            "ここが大切: 迷ったら『違い』『向いている人』『おすすめの選び方』の3点だけ先に確認してください。\n"
            f"{topic}の比較ポイント:\n"
            "・違い: \n"
            "・人気な理由: \n"
            "・向いている人: \n"
            "・選ぶときの判断ポイント: "
        )
    if article_type == "howto":
        if re.search(r"(数学|解き方|求め方|公式|積分|方程式|証明|回転体)", topic):
            current_line = f"補足: {current_hint}\n" if current_hint else ""
            extracted_block = ("\n".join(extracted_lines) + "\n") if extracted_lines else ""
            return (
                "まとめ\n"
                f"{current_line}"
                f"{extracted_block}"
                "ここは絶対に覚えておきましょう: 回転体の体積は『回転軸』『半径』『積分区間』の3点を先に確認すると解きやすくなります。\n"
                "重要ポイント: x軸まわりなら縦の長さ、y軸まわりなら横の長さを半径として式にします。\n"
                "解き方の流れ: 1. 回転軸を確認する 2. 半径を式にする 3. 積分区間を決める 4. 体積を積分で求める。\n"
                "よく間違える点: 半径をxで表すのかyで表すのかを取り違えないこと。"
            )
        current_line = f"補足: {current_hint}\n" if current_hint else ""
        extracted_block = ("\n".join(extracted_lines) + "\n") if extracted_lines else ""
        return (
            "まとめ\n"
            f"{current_line}"
            f"{extracted_block}"
            f"ここは絶対に覚えておきましょう: {topic}は最初に手順の全体像を押さえると迷いにくくなります。\n"
            "重要ポイント: 何をするか、注意点、失敗しやすい点をセットで確認することが大切です。\n"
            "解き方の流れ: 1. 全体手順を確認する 2. 各ステップを順番に進める 3. 注意点を見直す。\n"
            "よく間違える点: 途中の条件や前提を読み飛ばしたまま進めないこと。"
        )
    if article_type == "regulation":
        current_line = f"補足: {current_hint}\n" if current_hint else ""
        extracted_block = ("\n".join(extracted_lines) + "\n") if extracted_lines else ""
        return (
            "まとめ\n"
            f"{current_line}"
            f"{extracted_block}"
            f"ここが大切: {topic}は現状・影響対象・今後の見通しを分けて押さえると理解しやすいです。\n"
            "重要ポイント: 実務への影響がある論点から先に確認してください。\n"
            "時系列: \n影響対象: \n参照すべき公的資料: "
        )
    if profile == "literature":
        current_line = f"補足: {current_hint}\n" if current_hint else ""
        extracted_block = ("\n".join(extracted_lines) + "\n") if extracted_lines else ""
        return (
            "まとめ\n"
            f"{current_line}"
            f"{extracted_block}"
            "ここは絶対に覚えておきましょう: 作品紹介では『誰が書いたか』『どんな話か』『何が主題か』の3点が最も大切です。\n"
            "重要ポイント: 著者、あらすじ、登場人物、主題、教科書掲載の有無を最後に整理してください。\n"
            "読み取りの軸: 作品の背景と印象だけでなく、国語の授業や読書感想文で押さえる観点まで書くと伝わりやすくなります。"
        )
    current_line = f"補足: {current_hint}\n" if current_hint else ""
    extracted_block = ("\n".join(extracted_lines) + "\n") if extracted_lines else ""
    return (
        "まとめ\n"
        f"{current_line}"
        f"{extracted_block}"
        f"ここが大切: {topic}は結論と重要ポイントを最後にまとめ直すと理解しやすくなります。\n"
        "重要ポイント: \n"
        "補足: \n"
        "次に読むと理解が深まる点: "
    )


def build_rewrite_bubbles(
    source: SourceContent,
    query: str | None,
    article_type: str,
    dimension_results: dict[str, DimensionResult],
) -> list[RewriteBubble]:
    paragraphs = split_paragraphs(source.text)
    headings_preview = " / ".join(source.headings[:5]) if source.headings else "見出しが十分に確認できません"
    booster_words = suggested_title_boosters(article_type, query, source)
    visual_heavy = (source.image_count >= 3 and len(source.text[:2200]) < 1100) or has_figure_reference_dependency(source)
    low_text_volume = has_low_text_volume(source)

    threshold_ratio = {
        "query_match": 0.82,
        "answer_first": 0.82,
        "structure": 0.86,
        "reusability": 0.84,
        "trust": 0.9,
        "extract_value": 0.86,
    }

    def is_low(key: str) -> bool:
        result = dimension_results[key]
        return result.score < result.max_score * threshold_ratio[key]

    bubbles: list[RewriteBubble] = []

    if is_low("query_match"):
        bubbles.append(
            RewriteBubble(
                anchor="title",
                selector="",
                label="タイトル",
                headline="タイトルはかなり重要です。短い題名より、何が分かるかを長めに言い切る形へ寄せた方がよいです",
                why="最近の観察では、情報量の多いタイトルや『おすすめ・人気・比較』のような意図が分かる語を含むタイトルの方が拾われやすい傾向があります。",
                replacement=rewrite_title_example(source, query, article_type),
            )
        )

    if is_low("answer_first"):
        bubbles.append(
            RewriteBubble(
                anchor="intro",
                selector="",
                label="冒頭",
                headline="冒頭200〜300文字で結論が見える形に直した方がよいです",
                why="前置きが長いと、引用候補として拾われにくくなります。目次や前書きの役割も兼ねて、最初に答えと全体像を見せてください。",
                replacement=rewrite_intro_example(source, query, article_type),
            )
        )

    if is_low("structure"):
        bubbles.append(
            RewriteBubble(
                anchor="structure",
                selector="",
                label="構成",
                headline="見出しの役割を強くし、情報を用途ごとに分けた方がよいです",
                why="長文の連続よりも、結論・比較・手順・FAQのように役割が分かれた構成の方がAIに抜き出されやすくなります。今回の観察でも、構造が強いサイトはかなり安定していました。",
                replacement=rewrite_structure_example(source, query, article_type),
            )
        )

    if is_low("reusability"):
        bubbles.append(
            RewriteBubble(
                anchor="reusability",
                selector="",
                label="再利用しやすさ",
                headline="1段落1論点に寄せて、情報の型をそろえた方がよいです",
                why="AIは短い文、独立した段落、同じ粒度で並んだ情報を再利用しやすくします。強い言い切りや納得感のある表現は有利ですが、主観や脱線は分離してください。",
                replacement=rewrite_reusability_example(source, query, article_type),
            )
        )

    if is_low("trust"):
        bubbles.append(
            RewriteBubble(
                anchor="trust",
                selector="",
                label="信頼性",
                headline="著者・更新日・出典に加えて、公式性や一次情報とのつながりも見せた方がよいです",
                why="CodexやGeminiは出典だけでなく、公式ページ・公的資料・ブランド/IPの正しさもかなり気にする傾向があります。根拠や更新性が見えないと採用されにくくなります。",
                replacement=rewrite_trust_example(source),
            )
        )

    if is_low("extract_value"):
        bubbles.append(
            RewriteBubble(
                anchor="summary",
                selector="",
                label="抽出価値",
                headline="最後のまとめに『ここが大切』『絶対に覚えたい点』を入れて、短く抜き出せる形にした方がよいです",
                why="抽出価値は、最後のまとめをそのまま引用しやすい形にできているかで決まりやすいです。結論の再提示、重要ポイント、よく間違える点まで置くと短く引用されやすくなります。",
                replacement=rewrite_extract_example(article_type, query, source),
            )
        )

    if visual_heavy and len(bubbles) < 7:
        bubbles.append(
            RewriteBubble(
                anchor="structure",
                selector="",
                label="図表説明",
                headline="図や画像だけに頼らず、図の直下で『この図で何が分かるか』を本文でも説明した方がよいです",
                why="画像枚数が多い、または『図を見れば分かる』型の書き方が多いと、AIは要点を取り出しにくくなります。図そのものではなく、図の意味を文章で言い切る形に直してください。",
                replacement=(
                    "この図で分かること: \n"
                    "図を見ると分かる違い: \n"
                    "ここが大切: \n"
                    "結論: "
                ),
            )
        )

    if low_text_volume and len(bubbles) < 7:
        bubbles.append(
            RewriteBubble(
                anchor="reusability",
                selector="",
                label="文章量",
                headline="本文の情報量が少ないです。図や見出しだけでなく、言葉で説明する量を増やした方がよいです",
                why="特にGeminiは、本文に十分な情報があるページを主ソースとして使いやすい傾向があります。短すぎるページは、内容が正しくても採用されにくくなります。",
                replacement=text_volume_hint(article_type, query, source),
            )
        )

    if not has_preface_or_toc(source) and len(bubbles) < 7:
        bubbles.append(
            RewriteBubble(
                anchor="intro",
                selector="",
                label="前書き/目次",
                headline="前書きや目次が見えないので、最初に『この記事で分かること』と目次を置いた方がよいです",
                why="前書きや目次があると、読者にもAIにもページ全体の構造が伝わりやすくなります。特に結論先出しとの相性が良いです。",
                replacement=f"{build_intro_lead_block(source, query, article_type)}\n\n{build_toc_block(article_type)}",
            )
        )

    if not has_summary_emphasis(source) and not is_low("extract_value") and len(bubbles) < 7:
        emphasis_lines = summary_emphasis_lines(article_type, query, source)
        bubbles.append(
            RewriteBubble(
                anchor="summary",
                selector="",
                label="まとめ",
                headline="最後のまとめで『ここが大切』『先に押さえるポイント』を明示した方がよいです",
                why="重要点の強調は冒頭よりも、まとめや結論の再掲部分で効きやすいです。最後に何を覚えるべきかを言葉で示すと引用されやすくなります。",
                replacement="まとめ\n" + "\n".join(emphasis_lines),
            )
        )

    if not bubbles:
        bubbles.append(
            RewriteBubble(
                anchor="summary",
                selector="",
                label="改善余地",
                headline="大きく崩れてはいませんが、冒頭と構成をさらに明確にすると強くなります",
                why="全体の方向性は良くても、最初の結論と見出しの言い切りを強め、タイトルの情報量を増やすと引用されやすさが上がります。",
                replacement=f"{rewrite_title_example(source, query, article_type)}\n\n各H2の直下に要点箇条書きを1つ追加してください。",
            )
        )

    return bubbles[:7]


def build_page_rewrite_summary(article_type: str, query: str | None, source: SourceContent) -> list[str]:
    topic = best_topic_label(source, query)
    structure = " → ".join(ideal_structure_for(article_type))
    booster_words = suggested_title_boosters(article_type, query, source)
    return [
        f"タイトルで『{topic}』について何を答える記事かを長めに言い切り、{' / '.join(booster_words[:4])} のような意図語も入れる",
        "冒頭200〜300文字で結論と要点を先に出す",
        f"構成は {structure} の順に寄せる",
        "各H2の直下に短い要点箇条書きを置く",
        "著者名・更新日・出典に加え、公式ページや一次情報への導線を目立つ位置に置く",
    ]


def build_plan(source: SourceContent, query: str | None) -> RewritePlan:
    article_type = detect_article_type(source, query)
    dimension_results = evaluate_dimensions(source, query)
    scores = {key: value.score for key, value in dimension_results.items()}
    weakest = min(scores, key=scores.get) if scores else "answer_first"
    summary_map = {
        "query_match": "タイトルと冒頭をクエリ直結型に寄せ、タイトル自体の情報量も増やすと何に答える記事かが伝わりやすくなります。",
        "answer_first": "冒頭で結論を先に出し、目次のように全体像も見せるだけで、読者にもAIにも伝わり方がかなり変わります。",
        "structure": "見出しの役割を明確にし、情報を用途ごとに分けると抽出しやすくなります。構造の強さはかなり効きます。",
        "reusability": "1段落1論点に分け、納得感のある短い言い切りへ寄せると情報カードのように抜き出しやすくなります。",
        "trust": "著者・更新日・出典に加え、公式ページや一次情報とのつながりを見せるだけで採用されやすさが上がります。",
        "extract_value": "比較表や手順一覧に加えて、『おすすめ』『人気』の切り口を入れると再利用されやすくなります。",
    }
    return RewritePlan(
        article_type=ARTICLE_TYPE_LABELS.get(article_type, ARTICLE_TYPE_LABELS["general"]),
        summary=summary_map.get(weakest, "冒頭と構成を整理すると、全体の伝わりやすさが上がります。"),
        bubbles=build_rewrite_bubbles(source, query, article_type, dimension_results),
        page_rewrite=build_page_rewrite_summary(article_type, query, source),
        internal_scores=scores,
        meta={
            "evaluator": "codex_rule_based",
            "llm_used": False,
            "article_type_key": article_type,
            "dimension_notes": {key: value.note for key, value in dimension_results.items()},
        },
    )


def css_selector_for_tag(tag: Tag) -> str:
    if not hasattr(tag, "name") or not getattr(tag, "name", None):
        return "body"
    if tag.get("id"):
        return f"#{tag['id']}"

    segments: list[str] = []
    current: Tag | None = tag
    while current is not None and getattr(current, "name", None) and current.name not in {"[document]", "html"}:
        segment = current.name
        classes = [cls for cls in current.get("class", []) if isinstance(cls, str)]
        if classes:
            safe_classes = [re.sub(r"[^a-zA-Z0-9_-]", "", cls) for cls in classes[:2] if cls]
            if safe_classes:
                segment += "".join(f".{cls}" for cls in safe_classes)
        parent = current.parent if hasattr(current, "parent") else None
        if parent and hasattr(parent, "find_all"):
            same_name = [child for child in parent.find_all(current.name, recursive=False)]
            if len(same_name) > 1:
                segment += f":nth-of-type({same_name.index(current) + 1})"
        segments.append(segment)
        current = current.parent if hasattr(current, "parent") else None

    segments.reverse()
    return " > ".join(segments) or "body"


def normalize_for_match(text: str) -> str:
    return re.sub(r"\s+", "", normalize_text(text))


def find_best_text_match(soup: BeautifulSoup, selectors: list[str], target_text: str, minimum_length: int = 0) -> Tag | None:
    target_norm = normalize_for_match(target_text)
    target_words = tokenize_keywords(target_text)[:8]
    best_tag = None
    best_score = -1.0
    for selector in selectors:
        for candidate in soup.select(selector):
            text = normalize_text(candidate.get_text(" ", strip=True))
            if len(text) < minimum_length:
                continue
            cand_norm = normalize_for_match(text)
            if not cand_norm:
                continue
            score = 0.0
            if target_norm and target_norm in cand_norm:
                score += 3.0
            if target_norm and cand_norm in target_norm:
                score += 2.0
            if target_words:
                score += ratio_keywords_in_text(target_words, text) * 2.0
            if score > best_score:
                best_score = score
                best_tag = candidate
    return best_tag


def first_existing(soup: BeautifulSoup, selectors: list[str], minimum_length: int = 0) -> Tag | None:
    for selector in selectors:
        for candidate in soup.select(selector):
            text = normalize_text(candidate.get_text(" ", strip=True))
            if len(text) >= minimum_length:
                return candidate
    return None


def primary_content_root(soup: BeautifulSoup) -> Tag | BeautifulSoup:
    for selector in ["article", "main", "[role='main']", ".post", ".entry-content", ".article-body", ".content"]:
        candidate = soup.select_one(selector)
        if candidate is not None:
            return candidate
    return soup.body or soup


def next_meaningful_tag(tag: Tag | None, names: tuple[str, ...] = ("p", "ul", "ol", "table", "div")) -> Tag | None:
    current = tag
    while current is not None:
        current = current.find_next(names)
        if current is None:
            return None
        text = normalize_text(current.get_text(" ", strip=True))
        if len(text) >= 20:
            return current
    return None


def find_heading_section_target(root: Tag | BeautifulSoup, patterns: list[str]) -> Tag | None:
    regex = re.compile("|".join(patterns), flags=re.IGNORECASE)
    for heading in root.select("h1, h2, h3, h4"):
        heading_text = normalize_text(heading.get_text(" ", strip=True))
        if regex.search(heading_text):
            return next_meaningful_tag(heading) or heading
    return None


def choose_annotation_targets(source: SourceContent, plan: RewritePlan) -> None:
    if not source.raw_html or BeautifulSoup is None:
        return

    soup = BeautifulSoup(source.raw_html, "html.parser")
    root = primary_content_root(soup)
    paragraphs = split_paragraphs(source.text)
    longest_paragraph = max(paragraphs, key=len) if paragraphs else ""

    title_tag = find_best_text_match(root, ["h1", "h2"], source.title, 2) or first_existing(root, ["h1", "h2"])
    intro_tag = (next_meaningful_tag(title_tag, ("p", "div")) if title_tag else None)
    if intro_tag is None:
        intro_tag = find_best_text_match(root, ["p", "div"], paragraphs[0] if paragraphs else source.text[:120], 35) or first_existing(root, ["p", "div"], 35)

    structure_tag = (
        find_heading_section_target(root, [r"比較", r"手順", r"方法", r"ポイント", r"概要", r"目次"])
        or first_existing(root, ["h2", "h3", "ul", "table"], 4)
    )
    reusability_tag = find_best_text_match(root, ["p", "li"], longest_paragraph, 40) or intro_tag
    trust_tag = first_existing(root, ["time", "[datetime]", ".author", "[class*='author']", "[class*='date']", "[class*='source']", "footer"], 1)
    extract_tag = (
        find_heading_section_target(root, [r"要点", r"ポイント", r"重要", r"比較", r"一覧"])
        or first_existing(root, ["table", "ul", "ol", "h2"], 1)
        or structure_tag
    )
    summary_tag = (
        find_heading_section_target(root, [r"まとめ", r"結論", r"要点", r"重要ポイント", r"覚えて"])
        or find_best_text_match(root, ["p", "li", "h2", "h3"], paragraphs[-1] if paragraphs else source.text[-120:], 8)
        or extract_tag
    )

    fallback = soup.body
    targets = {
        "title": title_tag or fallback,
        "intro": intro_tag or title_tag or fallback,
        "structure": structure_tag or intro_tag or fallback,
        "reusability": reusability_tag or intro_tag or fallback,
        "trust": trust_tag or summary_tag or fallback,
        "extract": extract_tag or structure_tag or fallback,
        "summary": summary_tag or extract_tag or fallback,
    }

    for bubble in plan.bubbles:
        target = targets.get(bubble.anchor) or fallback
        bubble.selector = css_selector_for_tag(target) if target is not None else "body"


def overlay_css() -> str:
    return """
body.codex-annotated-page {
  --codex-accent: #b84f12;
  --codex-line: rgba(18, 23, 38, 0.14);
  --codex-panel: rgba(255, 252, 247, 0.96);
  --codex-text: #1f2430;
}
.codex-toolbar {
  position: fixed;
  top: 12px;
  right: 12px;
  width: min(300px, calc(100vw - 24px));
  max-height: calc(100vh - 24px);
  overflow: auto;
  z-index: 2147483640;
  background: var(--codex-panel);
  color: var(--codex-text);
  border: 1px solid var(--codex-line);
  border-radius: 16px;
  box-shadow: 0 14px 36px rgba(15, 23, 42, 0.16);
  padding: 12px 13px;
  backdrop-filter: blur(10px);
  font-family: "Yu Gothic UI", "Hiragino Sans", sans-serif;
}
.codex-toolbar h1 {
  margin: 0 0 4px;
  font-size: 16px;
  line-height: 1.35;
}
.codex-toolbar .codex-toolbar-meta {
  margin: 0 0 10px;
  font-size: 11px;
  color: #5b6476;
}
.codex-toolbar .codex-summary {
  margin: 0 0 10px;
  padding: 10px 11px;
  background: #fff8ef;
  border-radius: 12px;
  border: 1px solid rgba(184, 79, 18, 0.12);
  font-size: 12px;
  line-height: 1.55;
}
.codex-toolbar ul {
  margin: 0;
  padding-left: 16px;
}
.codex-toolbar li {
  margin-bottom: 7px;
  font-size: 12px;
  line-height: 1.55;
}
.codex-annot-target {
  outline: 2px solid rgba(184, 79, 18, 0.48) !important;
  outline-offset: 4px !important;
  background: linear-gradient(to bottom, rgba(184, 79, 18, 0.03), rgba(184, 79, 18, 0.07)) !important;
}
.codex-bubble {
  position: relative;
  width: min(340px, calc(100% - 12px));
  background: rgba(255, 252, 247, 0.98);
  border: 1px solid rgba(184, 79, 18, 0.16);
  border-radius: 16px;
  box-shadow: 0 16px 34px rgba(15, 23, 42, 0.14);
  padding: 10px 11px 9px;
  color: var(--codex-text);
  font-family: "Yu Gothic UI", "Hiragino Sans", sans-serif;
  margin: 12px 0 18px auto;
  z-index: 2;
}
.codex-bubble::before {
  content: "";
  position: absolute;
  top: -8px;
  left: 22px;
  width: 14px;
  height: 14px;
  background: rgba(255, 252, 247, 0.98);
  border-left: 1px solid rgba(184, 79, 18, 0.16);
  border-top: 1px solid rgba(184, 79, 18, 0.16);
  transform: rotate(45deg);
}
.codex-bubble.is-left::before {
  right: auto;
  left: 22px;
  border-right: none;
  border-bottom: none;
}
.codex-bubble-header {
  display: flex;
  align-items: center;
  gap: 7px;
  margin-bottom: 6px;
}
.codex-badge {
  flex: 0 0 auto;
  width: 22px;
  height: 22px;
  border-radius: 999px;
  display: grid;
  place-items: center;
  background: var(--codex-accent);
  color: #fff;
  font-size: 11px;
  font-weight: 700;
}
.codex-label {
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.03em;
  color: #7c3b10;
}
.codex-bubble h3 {
  margin: 0 0 6px;
  font-size: 14px;
  line-height: 1.45;
}
.codex-bubble p {
  margin: 0 0 8px;
  font-size: 12px;
  line-height: 1.6;
}
.codex-bubble .codex-block {
  margin-top: 8px;
  padding: 8px 9px;
  border-radius: 10px;
  background: #fff;
  border: 1px solid rgba(18, 23, 38, 0.08);
}
.codex-bubble .codex-block strong {
  display: block;
  margin-bottom: 5px;
  font-size: 11px;
  color: #6d7584;
}
.codex-bubble .codex-block div {
  font-size: 12px;
  line-height: 1.55;
}
@media (max-width: 900px) {
  .codex-toolbar {
    position: sticky;
    top: 0;
    width: calc(100vw - 16px);
    max-height: none;
    margin: 8px;
  }
  .codex-bubble {
    width: min(92vw, 360px);
    position: relative !important;
    margin: 10px 0 14px;
  }
}
"""


def toolbar_html(plan: RewritePlan) -> str:
    items = "\n".join(f"<li>{escape(item)}</li>" for item in plan.page_rewrite)
    return f"""
<aside class="codex-toolbar" aria-label="Codex rewrite guidance">
  <h1>ここを直すと伝わりやすくなります</h1>
  <p class="codex-toolbar-meta">評価方式: ルールベース / 記事タイプ推定: {escape(plan.article_type)}</p>
  <div class="codex-summary">{escape(plan.summary)}</div>
  <ul>{items}</ul>
</aside>
"""


def bubble_card_html(index: int, bubble: RewriteBubble) -> str:
    replacement = escape(bubble.replacement).replace("\n", "<br>")
    return f"""
<article class="codex-bubble codex-inline-note" data-bubble-index="{index}" data-anchor="{escape(bubble.anchor)}">
  <div class="codex-bubble-header">
    <div class="codex-badge">{index + 1}</div>
    <div class="codex-label">{escape(bubble.label)}</div>
  </div>
  <h3>{escape(bubble.headline)}</h3>
  <p>{escape(bubble.why)}</p>
  <div class="codex-block">
    <strong>こう直す例</strong>
    <div>{replacement}</div>
  </div>
</article>
"""


def inject_inline_bubbles(soup: BeautifulSoup, plan: RewritePlan) -> None:
    for index, bubble in enumerate(plan.bubbles):
        target = None
        try:
            if bubble.selector:
                target = soup.select_one(bubble.selector)
        except Exception:
            target = None
        if target is None:
            target = soup.body
        if target is None:
            continue

        existing_classes = target.get("class", [])
        if "codex-annot-target" not in existing_classes:
            target["class"] = list(existing_classes) + ["codex-annot-target"]

        fragment = BeautifulSoup(bubble_card_html(index, bubble), "html.parser")
        note = fragment.select_one(".codex-bubble")
        if note is None:
            continue

        if target.name == "body":
            target.append(note)
        else:
            target.insert_after(note)


def overlay_script(plan: RewritePlan) -> str:
    annotations = [
        {
            "index": index + 1,
            "selector": bubble.selector or "body",
        }
        for index, bubble in enumerate(plan.bubbles)
    ]
    annotations_json = json.dumps(annotations, ensure_ascii=False)
    cards_html = "".join(bubble_card_html(index, bubble) for index, bubble in enumerate(plan.bubbles))
    return f"""
<div class="codex-overlay-root" id="codex-overlay-root" aria-hidden="true">{cards_html}</div>
<script>
(function() {{
  const annotations = {annotations_json};
  const overlay = document.getElementById("codex-overlay-root");
  if (!overlay) return;
  const cards = Array.from(overlay.querySelectorAll(".codex-bubble"));

  function clamp(value, min, max) {{
    return Math.max(min, Math.min(max, value));
  }}

  function findElement(selector) {{
    if (!selector) return document.body;
    try {{
      return document.querySelector(selector) || document.body;
    }} catch (error) {{
      return document.body;
    }}
  }}

  function relayout() {{
    const docHeight = Math.max(document.documentElement.scrollHeight, document.body.scrollHeight, window.innerHeight);
    const docWidth = Math.max(document.documentElement.scrollWidth, document.body.scrollWidth, window.innerWidth);
    overlay.style.height = docHeight + "px";
    overlay.style.width = docWidth + "px";

    if (window.innerWidth <= 900) {{
      overlay.querySelectorAll(".codex-marker").forEach((marker) => marker.remove());
      cards.forEach((card, index) => {{
        const target = findElement(annotations[index].selector);
        if (target) target.classList.add("codex-annot-target");
        card.style.left = "";
        card.style.top = "";
        card.classList.remove("is-left");
      }});
      return;
    }}

    const used = [];

    cards.forEach((card, index) => {{
      const item = annotations[index];
      const target = findElement(item.selector);
      if (!target) return;

      target.classList.add("codex-annot-target");
      const rect = target.getBoundingClientRect();
      const pageX = window.scrollX;
      const pageY = window.scrollY;
      const targetLeft = rect.left + pageX;
      const targetRight = rect.right + pageX;
      const targetTop = rect.top + pageY;
      const targetBottom = rect.bottom + pageY;
      const cardWidth = 270;
      const sideGap = 18;

      let x = targetRight + sideGap;
      let placement = "right";
      if (targetRight + sideGap + cardWidth > docWidth - 12) {{
        if (targetLeft - sideGap - cardWidth >= 12) {{
          x = targetLeft - cardWidth - sideGap;
          placement = "left";
        }} else {{
          x = clamp(targetLeft, 12, docWidth - cardWidth - 12);
          placement = "below";
        }}
      }}

      const cardHeight = card.offsetHeight || 220;
      let y = placement === "below" ? targetBottom + 12 : Math.max(12, targetTop - 4 + index * 10);
      for (const box of used) {{
        const overlapX = !(x + cardWidth < box.left || x > box.right);
        const overlapY = !(y + cardHeight + 12 < box.top || y > box.bottom);
        if (overlapX && overlapY) {{
          y = box.bottom + 14;
        }}
      }}

      card.style.left = x + "px";
      card.style.top = y + "px";
      card.classList.toggle("is-left", placement === "left");

      let marker = overlay.querySelector(`.codex-marker[data-marker-index="${{index}}"]`);
      if (!marker) {{
        marker = document.createElement("div");
        marker.className = "codex-marker";
        marker.dataset.markerIndex = String(index);
        marker.textContent = String(index + 1);
        overlay.appendChild(marker);
      }}
      marker.style.left = (targetLeft - 8) + "px";
      marker.style.top = (targetTop - 10) + "px";

      used.push({{
        left: x,
        right: x + cardWidth,
        top: y,
        bottom: y + cardHeight
      }});
    }});
  }}

  window.addEventListener("load", relayout, {{ passive: true }});
  window.addEventListener("resize", relayout, {{ passive: true }});
  window.addEventListener("scroll", relayout, {{ passive: true }});
  setTimeout(relayout, 400);
  setTimeout(relayout, 1400);
  relayout();
}})();
</script>
"""


def annotated_original_html(source: SourceContent, plan: RewritePlan) -> str:
    if not source.raw_html or BeautifulSoup is None:
        return synthetic_preview_html(source, plan)

    soup = BeautifulSoup(source.raw_html, "html.parser")

    if soup.html is None:
        wrapper = BeautifulSoup("<html><head></head><body></body></html>", "html.parser")
        if soup.body:
            wrapper.body.extend(soup.body.contents)
        else:
            wrapper.body.append(soup)
        soup = wrapper

    if soup.head is None:
        head = soup.new_tag("head")
        soup.html.insert(0, head)
    if soup.body is None:
        body = soup.new_tag("body")
        soup.html.append(body)

    for meta in soup.select("meta[http-equiv], meta[content-security-policy]"):
        http_equiv = (meta.get("http-equiv") or "").lower()
        if http_equiv == "content-security-policy" or meta.has_attr("content-security-policy"):
            meta.decompose()

    if source.url:
        for existing_base in soup.head.select("base"):
            existing_base.decompose()
        base = soup.new_tag("base", href=source.url)
        soup.head.insert(0, base)

    body_classes = soup.body.get("class", [])
    if "codex-annotated-page" not in body_classes:
        soup.body["class"] = list(body_classes) + ["codex-annotated-page"]

    style_tag = soup.new_tag("style")
    style_tag.string = overlay_css()
    soup.head.append(style_tag)

    soup.body.insert(0, BeautifulSoup(toolbar_html(plan), "html.parser"))
    inject_inline_bubbles(soup, plan)
    return str(soup)


def synthetic_preview_html(source: SourceContent, plan: RewritePlan) -> str:
    title = escape(source.title or "記事プレビュー")
    paragraphs = split_paragraphs(source.text)[:8]
    headings_html = "".join(f"<li>{escape(item)}</li>" for item in source.headings[:8])
    body_html = "\n".join(f"<p>{escape(paragraph)}</p>" for paragraph in paragraphs)
    bubble_cards = "".join(bubble_card_html(index, bubble) for index, bubble in enumerate(plan.bubbles))
    rewrite_items = "".join(f"<li>{escape(item)}</li>" for item in plan.page_rewrite)
    return f"""<!DOCTYPE html>
<html lang="ja">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>rewrite preview</title>
  <style>
    body {{
      margin: 0;
      background: linear-gradient(180deg, #f6efe4 0%, #fffdf9 100%);
      color: #1f2430;
      font-family: "Yu Gothic UI", "Hiragino Sans", sans-serif;
    }}
    .page {{
      max-width: 1120px;
      margin: 0 auto;
      padding: 20px;
      display: grid;
      grid-template-columns: minmax(0, 1fr) 300px;
      gap: 18px;
    }}
    .preview {{
      background: white;
      border-radius: 22px;
      padding: 24px;
      box-shadow: 0 20px 42px rgba(15, 23, 42, 0.12);
    }}
    .sidebar {{
      position: sticky;
      top: 12px;
      align-self: start;
      display: grid;
      gap: 10px;
    }}
    h1 {{
      margin: 0 0 14px;
      font-size: 30px;
      line-height: 1.35;
    }}
    p, li {{
      font-size: 14px;
      line-height: 1.8;
    }}
    .summary {{
      padding: 12px 14px;
      border-radius: 14px;
      background: #fff5e9;
      border: 1px solid rgba(184, 79, 18, 0.14);
    }}
    .bubble {{
      background: rgba(255, 252, 246, 0.98);
      border: 1px solid rgba(184, 79, 18, 0.16);
      border-radius: 16px;
      box-shadow: 0 16px 34px rgba(15, 23, 42, 0.12);
      padding: 11px;
    }}
    .bubble .label {{
      color: #7c3b10;
      font-size: 11px;
      font-weight: 700;
      margin-bottom: 6px;
    }}
    .bubble h3 {{
      margin: 0 0 6px;
      font-size: 14px;
      line-height: 1.45;
    }}
    .bubble .block {{
      margin-top: 8px;
      padding: 8px 9px;
      border-radius: 10px;
      background: #fff;
      border: 1px solid rgba(18, 23, 38, 0.08);
      font-size: 12px;
      line-height: 1.55;
    }}
    @media (max-width: 900px) {{
      .page {{
        grid-template-columns: 1fr;
      }}
      .sidebar {{
        position: static;
      }}
    }}
  </style>
</head>
<body>
  <div class="page">
    <main class="preview">
      <h1>{title}</h1>
      <div class="summary">{escape(plan.summary)}</div>
      <h2>推定構成の課題</h2>
      <ul>{rewrite_items}</ul>
      <h2>見出し</h2>
      <ul>{headings_html or "<li>見出しを十分に取得できませんでした</li>"}</ul>
      <h2>本文プレビュー</h2>
      {body_html or "<p>本文がありません。</p>"}
    </main>
    <aside class="sidebar">{bubble_cards}</aside>
  </div>
</body>
</html>
"""


def generate_report_html(source: SourceContent, plan: RewritePlan) -> str:
    if source.raw_html:
        choose_annotation_targets(source, plan)
        return annotated_original_html(source, plan)
    return synthetic_preview_html(source, plan)


def write_report_html(output_path: Path, html: str) -> Path:
    output_path.write_text(html, encoding="utf-8")
    return output_path.resolve()


def read_text_input(path: str | None, direct_text: str | None) -> str:
    if direct_text:
        return normalize_text(direct_text)
    if path:
        return normalize_text(Path(path).read_text(encoding="utf-8"))
    if not sys.stdin.isatty():
        return normalize_text(sys.stdin.read())
    return ""


def prompt_for_missing_input() -> str:
    print("URL または本文を貼り付けて Enter を押してください。")
    print("URLなら1行でOKです。本文を貼る場合は最後に Ctrl+Z を押して Enter で終了します。")
    first_line = sys.stdin.readline()
    if not first_line:
        return ""
    first_line = first_line.rstrip("\r\n")
    if is_probable_url(first_line):
        return first_line
    remaining = sys.stdin.read()
    combined = first_line + ("\n" + remaining if remaining else "")
    return normalize_text(combined)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="URLの元ページをできるだけ保ったまま、改善吹き出しを重ねたプレビューHTMLを生成します。"
    )
    parser.add_argument("input_value", nargs="?", help="URLまたは本文。URLならそのまま渡せます。")
    parser.add_argument("--url", help="評価したいURL")
    parser.add_argument("--title", help="本文直入力時のタイトル")
    parser.add_argument("--query", help="任意の検索クエリ")
    parser.add_argument("--text", help="本文文字列")
    parser.add_argument("--text-file", help="本文テキストファイル")
    parser.add_argument("--report-html", default="rewrite_preview.html", help="出力するHTMLファイル")
    parser.add_argument("--json-out", help="内部評価や注釈データをJSON保存するパス")
    parser.add_argument("--no-open", action="store_true", help="生成後にHTMLを自動で開かない")
    return parser.parse_args()


def main() -> int:
    args = parse_args()

    input_value = args.input_value or ""
    url = args.url
    text = read_text_input(args.text_file, args.text)
    title = args.title

    if input_value and is_probable_url(input_value) and not url:
        url = input_value
    elif input_value and not text:
        text = normalize_text(input_value)

    if not url and not text:
        interactive = prompt_for_missing_input()
        if is_probable_url(interactive):
            url = interactive
        else:
            text = interactive

    if not url and not text:
        print("URL または 本文テキストを指定してください。例: --url https://example.com もしくは --text-file article.txt")
        return 1

    if url:
        try:
            raw_html, final_url = fetch_url(url)
            source = build_source_content(url=final_url, title=title, text=text, raw_html=raw_html)
        except Exception as error:
            print(f"URLの取得に失敗しました: {describe_fetch_error(error)}", file=sys.stderr)
            return 1
    else:
        source = build_source_content(url=None, title=title, text=text, raw_html=None)

    if not source.title:
        paragraphs = split_paragraphs(source.text)
        source.title = safe_excerpt(paragraphs[0], 48) if paragraphs else "タイトル未設定"

    plan = build_plan(source, args.query)
    report_html = generate_report_html(source, plan)
    report_path = write_report_html(Path(args.report_html), report_html)

    if args.json_out:
        Path(args.json_out).write_text(
            json.dumps(plan.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    auto_opened = False
    if not args.no_open:
        auto_opened = webbrowser.open(report_path.as_uri())

    print(
        json.dumps(
            {
                "report_html": str(report_path),
                "evaluator": "codex_rule_based",
                "llm_used": False,
                "auto_opened": auto_opened,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
