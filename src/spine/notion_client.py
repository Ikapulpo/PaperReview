"""Notion API client for 週刊スパイン database.

Creates one page per weekly issue:
  - Issue (title): e.g. "Vol.15 — 2026-W15"
  - Week (date): Monday of the week
  - Status (status): Draft
  - Source (select): Claude Code
  - Topics (multi_select): aggregated from all papers
  - Intro (JP) (text): smart commentary + overall summary
  - Highlights (text): bullet-point headlines
  - Body (JP) (text): per-paper short summaries
  - Papers (list) (text): title/PMID/DOI/URL list

★ papers are sorted first by interest area tag [AI] → [適応] → [基礎] → [材料],
followed by 関心領域外 papers.

Database ID: cec3526e-3831-4769-a814-d8993576ad5e
Data source / collection ID: 72274ed0-2f08-47f5-b8a6-8344a4b65a87
"""

import logging
import re
import time
from datetime import datetime, timedelta

from notion_client import Client as NotionSDK
from notion_client.errors import APIResponseError

from src.config import config
from src.spine.scorer import INTEREST_AREAS, SpineScoredArticle

logger = logging.getLogger(__name__)

DATABASE_ID = "cec3526e-3831-4769-a814-d8993576ad5e"

# Canonical tag order for ★ papers
TAG_ORDER = ["AI", "適応", "基礎", "材料"]

# All valid Topics options for the database
VALID_TOPICS = [
    "Degenerative", "Deformity", "Trauma", "Tumor", "Infection",
    "OVF/Osteoporosis", "Cervical", "Lumbar", "Minimally invasive",
    "Endoscopic", "Navigation/Robotics", "Complications", "Outcomes",
    "Biomechanics", "脊椎外科とAI", "脊椎外科手術の適応評価",
    "脊椎の基礎研究", "バイオマテリアル",
]


def _rich_text(content: str) -> list[dict]:
    if not content:
        return []
    return [{"type": "text", "text": {"content": content[:2000]}}]


def _extract_text(rich_text_list: list) -> str:
    """Extract plain text from Notion rich_text property."""
    return "".join(
        t.get("plain_text", "") or t.get("text", {}).get("content", "")
        for t in rich_text_list
    )


def _sort_starred_papers(
    scored_papers: list[SpineScoredArticle],
) -> list[SpineScoredArticle]:
    """Sort papers: ★ papers first by tag order, then 関心領域外.

    Within each tag group, papers are sorted by descending score.
    """
    starred = [s for s in scored_papers if s.is_starred]
    unstarred = [s for s in scored_papers if not s.is_starred]

    # Group starred papers by their primary tag
    tag_groups: dict[str, list[SpineScoredArticle]] = {t: [] for t in TAG_ORDER}
    for s in starred:
        tag = s.primary_tag
        if tag in tag_groups:
            tag_groups[tag].append(s)
        else:
            # Fallback: put under first matched tag
            for t in TAG_ORDER:
                if t in s.area_tags:
                    tag_groups[t].append(s)
                    break

    # Build sorted list: tag order, then score within each group
    result = []
    for tag in TAG_ORDER:
        group = tag_groups[tag]
        group.sort(key=lambda x: x.total_score, reverse=True)
        result.extend(group)

    # Unstarred papers by score
    unstarred.sort(key=lambda x: x.total_score, reverse=True)
    result.extend(unstarred)

    return result


class SpineNotionClient:
    """Client for posting weekly spine newsletter issues to Notion."""

    RATE_LIMIT_DELAY = 0.35

    def __init__(self):
        api_key = config.notion_api_key
        if not api_key:
            raise ValueError(
                "NOTION_API_KEY is required. Set it in .env or as an environment variable."
            )
        self.client = NotionSDK(auth=api_key)
        self.database_id = config.spine_notion_database_id or DATABASE_ID

    # ── Duplicate detection ─────────────────────────────────────────

    def get_existing_pmids(self) -> set[str]:
        """Fetch all PMIDs already posted in the database.

        Parses the 'Papers (list)' and 'Body (JP)' properties of all
        existing issues to extract PMIDs.
        """
        pmids: set[str] = set()
        has_more = True
        start_cursor = None

        while has_more:
            try:
                time.sleep(self.RATE_LIMIT_DELAY)
                kwargs = {
                    "database_id": self.database_id,
                    "page_size": 100,
                }
                if start_cursor:
                    kwargs["start_cursor"] = start_cursor

                resp = self.client.databases.query(**kwargs)
                for page in resp.get("results", []):
                    props = page.get("properties", {})

                    # Extract from Papers (list)
                    papers_list_prop = props.get("Papers (list)", {})
                    papers_text = _extract_text(
                        papers_list_prop.get("rich_text", [])
                    )
                    pmids.update(re.findall(r"PMID:\s*(\d+)", papers_text))

                    # Also check Body (JP) as backup
                    body_prop = props.get("Body (JP)", {})
                    body_text = _extract_text(body_prop.get("rich_text", []))
                    pmids.update(re.findall(r"PMID:\s*(\d+)", body_text))

                has_more = resp.get("has_more", False)
                start_cursor = resp.get("next_cursor")

            except APIResponseError as e:
                logger.warning(f"Failed to query existing pages: {e}")
                break

        logger.info(f"Found {len(pmids)} existing PMIDs in spine database")
        return pmids

    # ── Smart weekly commentary ─────────────────────────────────────

    def _generate_weekly_comment(
        self,
        scored_papers: list[SpineScoredArticle],
        total_before_dedup: int,
        duplicates_removed: int,
    ) -> str:
        """Generate a witty, contextual opening comment for the week."""
        n = len(scored_papers)
        starred = [s for s in scored_papers if s.is_starred]
        n_starred = len(starred)

        if n == 0:
            return (
                "今週は脊椎関連の新規論文はありませんでした。"
                "静かな一週間ですが、次週の新着に期待しましょう。"
            )

        comment_parts = []

        # Opening: quantity + quality assessment
        if n_starred >= 5:
            comment_parts.append(
                f"今週は豊作！ 関心領域にヒットする論文が{n_starred}件もあります。"
                "コーヒー片手にじっくりどうぞ。"
            )
        elif n_starred >= 3:
            comment_parts.append(
                f"今週は{n_starred}件の注目論文あり。"
                "忙しい週でもこれだけは目を通しておきたいところ。"
            )
        elif n_starred >= 1:
            comment_parts.append(
                f"今週の注目は★{n_starred}件。"
                "サッとチェックして明日の手術に活かしましょう。"
            )
        elif n >= 10:
            comment_parts.append(
                f"今週は{n}件と量は多めですが、"
                "関心領域ど真ん中の論文は少なめの週です。"
            )
        elif n <= 3:
            comment_parts.append(
                f"今週は{n}件と少なめ。"
                "学会シーズンでしょうか — 次週に期待です。"
            )
        else:
            comment_parts.append(
                f"今週のスパインジャーナルから{n}件をお届けします。"
            )

        # Interest area highlights
        area_counts: dict[str, int] = {}
        for s in starred:
            for area in s.matched_areas:
                tag = INTEREST_AREAS[area]["tag"]
                area_counts[tag] = area_counts.get(tag, 0) + 1

        if area_counts:
            area_summary = "、".join(
                f"[{tag}]{count}件" for tag, count in area_counts.items()
            )
            comment_parts.append(f"内訳: {area_summary}。")

        # Dedup info
        if duplicates_removed > 0:
            comment_parts.append(
                f"\n※ 過去に取り上げた{duplicates_removed}件は除外済みです。"
            )

        return " ".join(comment_parts)

    # ── Build newsletter content ────────────────────────────────────

    def _get_week_monday(self) -> str:
        today = datetime.now().date()
        monday = today - timedelta(days=today.weekday())
        return monday.isoformat()

    def _get_issue_label(self) -> str:
        now = datetime.now()
        week_num = now.isocalendar()[1]
        return f"Vol.{week_num} — {now.year}-W{week_num:02d}"

    def _build_intro(
        self,
        scored_papers: list[SpineScoredArticle],
        total_before_dedup: int,
        duplicates_removed: int,
    ) -> str:
        """Build intro with smart commentary."""
        comment = self._generate_weekly_comment(
            scored_papers, total_before_dedup, duplicates_removed
        )
        date_range = self._date_range_str()
        starred = sum(1 for s in scored_papers if s.is_starred)

        lines = [
            comment,
            "",
            f"検索期間: {date_range} | 新規論文: {len(scored_papers)}件"
            f"（★{starred}件 / 関心領域外{len(scored_papers) - starred}件）",
        ]

        if duplicates_removed > 0:
            lines[-1] += f" | 既出{duplicates_removed}件を除外"

        return "\n".join(lines)

    def _build_highlights(self, scored_papers: list[SpineScoredArticle]) -> str:
        lines = []
        for s in scored_papers[:10]:
            if s.is_starred:
                tags = ",".join(s.area_tags)
                prefix = f"★[{tags}]"
            else:
                prefix = "関心領域外"
            lines.append(
                f"• {prefix} {s.paper.title[:100]} "
                f"({s.paper.first_author} et al., {s.paper.journal})"
            )
        return "\n".join(lines)

    def _build_body(self, scored_papers: list[SpineScoredArticle]) -> str:
        sections = []
        for i, s in enumerate(scored_papers, 1):
            p = s.paper
            if s.is_starred:
                tags = ",".join(s.area_tags)
                area_label = f"★ [{tags}]"
            else:
                area_label = "関心領域外"

            section = [
                f"── #{i} {area_label} ──",
                f"{p.title}",
                f"{p.first_author} et al. | {p.journal} | {p.pub_date}",
                f"Score: {s.total_score:.2f} | Areas: {', '.join(s.matched_areas) if s.matched_areas else 'なし'}",
                f"PMID: {p.pmid} | {p.url}",
            ]
            if p.doi:
                section.append(f"DOI: {p.doi}")
            if p.abstract:
                excerpt = p.abstract[:300]
                if len(p.abstract) > 300:
                    excerpt += "..."
                section.append(f"\n{excerpt}")

            sections.append("\n".join(section))

        return "\n\n".join(sections)

    def _build_papers_list(self, scored_papers: list[SpineScoredArticle]) -> str:
        lines = []
        for s in scored_papers:
            p = s.paper
            parts = [f"• {p.title}"]
            parts.append(f"  PMID: {p.pmid}")
            if p.doi:
                parts.append(f"  DOI: {p.doi}")
            parts.append(f"  URL: {p.url}")
            lines.append("\n".join(parts))
        return "\n".join(lines)

    def _date_range_str(self, days: int = 7) -> str:
        end = datetime.now()
        start = end - timedelta(days=days)
        return f"{start.strftime('%Y/%m/%d')} – {end.strftime('%Y/%m/%d')}"

    def _collect_all_topics(
        self, scored_papers: list[SpineScoredArticle],
    ) -> list[str]:
        all_topics = set()
        for s in scored_papers:
            all_topics.update(s.matched_areas)
        # Only include valid database topic options
        return sorted(t for t in all_topics if t in VALID_TOPICS)

    # ── Post to Notion ──────────────────────────────────────────────

    def post_weekly_issue(
        self,
        scored_papers: list[SpineScoredArticle],
        days: int = 7,
        total_before_dedup: int = 0,
        duplicates_removed: int = 0,
    ) -> str:
        """Post a weekly newsletter issue to the Notion database."""
        if not self.database_id:
            raise ValueError("SPINE_NOTION_DATABASE_ID is required.")

        # Sort: ★ papers first by tag order, then 関心領域外
        scored_papers = _sort_starred_papers(scored_papers)

        if not scored_papers:
            intro = self._generate_weekly_comment(
                [], total_before_dedup, duplicates_removed
            )
            properties = {
                "Issue": {"title": _rich_text(self._get_issue_label())},
                "Week": {"date": {"start": self._get_week_monday()}},
                "Status": {"status": {"name": "Draft"}},
                "Source": {"select": {"name": "Claude Code"}},
                "Intro (JP)": {"rich_text": _rich_text(intro)},
            }
            page = self.client.pages.create(
                parent={"database_id": self.database_id},
                properties=properties,
            )
            return page.get("url", "")

        intro = self._build_intro(
            scored_papers, total_before_dedup, duplicates_removed
        )
        highlights = self._build_highlights(scored_papers)
        body = self._build_body(scored_papers)
        papers_list = self._build_papers_list(scored_papers)
        all_topics = self._collect_all_topics(scored_papers)

        properties = {
            "Issue": {"title": _rich_text(self._get_issue_label())},
            "Week": {"date": {"start": self._get_week_monday()}},
            "Status": {"status": {"name": "Draft"}},
            "Source": {"select": {"name": "Claude Code"}},
            "Topics": {"multi_select": [{"name": t} for t in all_topics]},
            "Intro (JP)": {"rich_text": _rich_text(intro)},
            "Highlights": {"rich_text": _rich_text(highlights)},
            "Body (JP)": {"rich_text": _rich_text(body)},
            "Papers (list)": {"rich_text": _rich_text(papers_list)},
        }

        children = self._build_page_blocks(scored_papers, intro)

        try:
            time.sleep(self.RATE_LIMIT_DELAY)
            first_batch = children[:100]
            remaining = children[100:]

            page = self.client.pages.create(
                parent={"database_id": self.database_id},
                properties=properties,
                children=first_batch,
            )
            page_id = page["id"]
            page_url = page.get("url", "")

            for i in range(0, len(remaining), 100):
                time.sleep(self.RATE_LIMIT_DELAY)
                batch = remaining[i:i + 100]
                self.client.blocks.children.append(
                    block_id=page_id, children=batch,
                )

            logger.info(f"Posted weekly spine issue to Notion: {page_url}")
            return page_url

        except APIResponseError as e:
            if e.status == 429:
                logger.warning("Rate limited. Retrying in 2s...")
                time.sleep(2.0)
                try:
                    page = self.client.pages.create(
                        parent={"database_id": self.database_id},
                        properties=properties,
                        children=children[:100],
                    )
                    return page.get("url", "")
                except APIResponseError:
                    logger.error("Retry failed")
                    raise
            else:
                logger.error(f"Notion API error: {e}")
                raise

    def _build_page_blocks(
        self,
        scored_papers: list[SpineScoredArticle],
        intro: str,
    ) -> list[dict]:
        """Build rich page body blocks."""
        blocks = []

        # Weekly comment callout
        blocks.append({
            "object": "block",
            "type": "callout",
            "callout": {
                "rich_text": _rich_text(intro),
                "icon": {"type": "emoji", "emoji": "🦴"},
            },
        })

        blocks.append({"object": "block", "type": "divider", "divider": {}})

        # Stats heading
        blocks.append({
            "object": "block",
            "type": "heading_2",
            "heading_2": {"rich_text": _rich_text("📊 関心領域別サマリ")},
        })

        starred = [s for s in scored_papers if s.is_starred]
        unstarred = [s for s in scored_papers if not s.is_starred]

        area_counts: dict[str, int] = {}
        for s in starred:
            for area in s.matched_areas:
                area_counts[area] = area_counts.get(area, 0) + 1

        stats_lines = [
            f"新規論文数: {len(scored_papers)} "
            f"(★{len(starred)}件 / 関心領域外{len(unstarred)}件)",
        ]
        for area, count in sorted(
            area_counts.items(), key=lambda x: x[1], reverse=True,
        ):
            tag = INTEREST_AREAS.get(area, {}).get("tag", "")
            stats_lines.append(f"  • [{tag}] {area}: {count}件")

        blocks.append({
            "object": "block",
            "type": "paragraph",
            "paragraph": {"rich_text": _rich_text("\n".join(stats_lines))},
        })

        blocks.append({"object": "block", "type": "divider", "divider": {}})

        # ★ section header
        if starred:
            blocks.append({
                "object": "block",
                "type": "heading_2",
                "heading_2": {"rich_text": _rich_text("★ 関心領域内")},
            })

        # Each paper
        for rank, s in enumerate(scored_papers, 1):
            p = s.paper

            # Section separator between starred and unstarred
            if not s.is_starred and rank == len(starred) + 1:
                blocks.append({
                    "object": "block",
                    "type": "heading_2",
                    "heading_2": {"rich_text": _rich_text("関心領域外")},
                })

            if s.is_starred:
                tags = ",".join(s.area_tags)
                heading = f"★ #{rank} [{tags}] {p.title}"
            else:
                heading = f"#{rank} {p.title}"

            blocks.append({
                "object": "block",
                "type": "heading_3",
                "heading_3": {"rich_text": _rich_text(heading)},
            })

            areas_str = (
                ", ".join(s.matched_areas) if s.matched_areas else "関心領域外"
            )
            meta = (
                f"{p.first_author} et al. | {p.journal} | {p.pub_date}\n"
                f"Score: {s.total_score:.2f} | Areas: {areas_str}"
            )
            blocks.append({
                "object": "block",
                "type": "paragraph",
                "paragraph": {"rich_text": _rich_text(meta)},
            })

            blocks.append({
                "object": "block",
                "type": "bookmark",
                "bookmark": {"url": p.url},
            })

            if p.abstract:
                blocks.append({
                    "object": "block",
                    "type": "toggle",
                    "toggle": {
                        "rich_text": _rich_text("Abstract"),
                        "children": [{
                            "object": "block",
                            "type": "paragraph",
                            "paragraph": {
                                "rich_text": _rich_text(p.abstract[:2000]),
                            },
                        }],
                    },
                })

            blocks.append(
                {"object": "block", "type": "divider", "divider": {}}
            )

        return blocks

    def verify_connection(self) -> bool:
        try:
            db = self.client.databases.retrieve(database_id=self.database_id)
            title_parts = db.get("title", [])
            title = "".join(t.get("plain_text", "") for t in title_parts)
            logger.info(f"Connected to Notion database: {title}")
            return True
        except APIResponseError as e:
            logger.error(f"Failed to connect to Notion: {e}")
            return False
