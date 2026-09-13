"""Spine pipeline: PubMed search → Dedup → Scoring → Notion newsletter post."""

import logging
from datetime import datetime

from src.spine.search import search_spine_papers
from src.spine.scorer import SpineScorer

logger = logging.getLogger(__name__)


def _deduplicate(papers, existing_pmids: set[str]) -> tuple[list, int]:
    """Remove papers whose PMIDs are already in Notion.

    Returns (new_papers, num_removed).
    """
    new_papers = [p for p in papers if p.pmid not in existing_pmids]
    removed = len(papers) - len(new_papers)
    return new_papers, removed


def execute_spine_pipeline(
    days: int = 7, max_papers: int = 30, post_to_notion: bool = True,
) -> dict:
    """Execute the full weekly spine review pipeline.

    Args:
        days: Number of days to look back.
        max_papers: Maximum papers to include in the newsletter.
        post_to_notion: Whether to post to Notion.

    Returns:
        Summary dict.
    """
    start_time = datetime.now()
    logger.info(f"=== Spine pipeline start: {start_time.isoformat()} ===")

    # Step 1: Search PubMed
    print(f"🔍 PubMed検索中（過去{days}日間の脊椎論文 — 6ジャーナル）...")
    papers = search_spine_papers(days=days)

    if not papers:
        msg = "新しい脊椎論文は見つかりませんでした。"
        print(f"  {msg}")
        logger.info(msg)
        return {"papers_found": 0, "posted": False}

    total_found = len(papers)
    print(f"  → {total_found}件の論文を取得")

    # Step 2: Deduplicate against existing Notion entries
    duplicates_removed = 0
    notion = None
    if post_to_notion:
        print("🔄 過去の投稿と重複チェック中...")
        try:
            from src.spine.notion_client import SpineNotionClient
            notion = SpineNotionClient()
            existing_pmids = notion.get_existing_pmids()
            papers, duplicates_removed = _deduplicate(papers, existing_pmids)
            if duplicates_removed > 0:
                print(f"  → {duplicates_removed}件を既出として除外（残り: {len(papers)}件）")
            else:
                print(f"  → 重複なし（{len(papers)}件すべて新規）")
        except ValueError as e:
            logger.warning(f"Dedup skipped (Notion not configured): {e}")
            print(f"  ⚠ 重複チェックスキップ: {e}")

    # Step 3: Score and rank
    if not papers:
        print("\n📭 すべての論文が過去に取り上げ済みでした。新規論文はありません。")
        if post_to_notion and notion:
            try:
                notion_url = notion.post_weekly_issue(
                    [], days=days,
                    total_before_dedup=total_found,
                    duplicates_removed=duplicates_removed,
                )
                print(f"  ✓ Notion投稿完了（新規なし）: {notion_url}")
            except Exception as e:
                print(f"  ✗ Notion投稿失敗: {e}")
        return {
            "papers_found": total_found,
            "duplicates_removed": duplicates_removed,
            "papers_new": 0,
            "posted": True,
        }

    print("📊 関心領域スコアリング中...")
    scorer = SpineScorer()
    scored = scorer.score_and_rank(papers)
    top = scored[:max_papers]

    starred = [s for s in top if s.is_starred]
    unstarred = [s for s in top if not s.is_starred]

    # Display results
    print(f"\n{'='*60}")
    if len(starred) >= 5:
        print("  🎯 今週は豊作！ 関心領域ヒット多数")
    elif len(starred) >= 3:
        print("  ⭐ 今週は注目論文あり — チェック推奨")
    elif len(starred) >= 1:
        print(f"  📝 ★{len(starred)}件の関心領域ヒットあり")
    elif len(top) <= 3:
        print("  📭 今週は少なめ — 次週に期待")
    else:
        print("  📋 今週の脊椎論文をお届けします")
    print(
        f"  検索期間: 過去{days}日間 | "
        f"新規: {len(scored)}件（★{len(starred)} / 関心領域外{len(unstarred)}）",
        end="",
    )
    if duplicates_removed > 0:
        print(f"（既出{duplicates_removed}件除外）")
    else:
        print()
    print(f"{'='*60}\n")

    # ★ papers first
    if starred:
        print("  ── ★ 関心領域内 ──")
        for rank, s in enumerate(starred, 1):
            p = s.paper
            tags = ",".join(s.area_tags)
            print(f"  ★#{rank} [スコア: {s.total_score:.2f}] [{tags}]")
            print(f"     {p.title}")
            print(f"     {p.first_author} et al. | {p.journal} | {p.pub_date}")
            print(f"     {p.url}")
            print()

    # 関心領域外
    if unstarred:
        print("  ── 関心領域外 ──")
        for rank, s in enumerate(unstarred, len(starred) + 1):
            p = s.paper
            print(f"  #{rank} [スコア: {s.total_score:.2f}]")
            print(f"     {p.title}")
            print(f"     {p.first_author} et al. | {p.journal} | {p.pub_date}")
            print(f"     {p.url}")
            print()

    # Step 4: Post to Notion
    notion_url = ""
    if post_to_notion:
        print("📝 Notionに投稿中（週刊スパイン）...")
        try:
            if notion is None:
                from src.spine.notion_client import SpineNotionClient
                notion = SpineNotionClient()
            notion_url = notion.post_weekly_issue(
                top, days=days,
                total_before_dedup=total_found,
                duplicates_removed=duplicates_removed,
            )
            print(f"  ✓ Notion投稿完了: {notion_url}")
        except ValueError as e:
            logger.warning(f"Notion posting skipped: {e}")
            print(f"  ⚠ Notion投稿スキップ: {e}")
        except Exception as e:
            logger.error(f"Notion posting failed: {e}", exc_info=True)
            print(f"  ✗ Notion投稿失敗: {e}")
    else:
        print("  (Notion投稿: スキップ)")

    elapsed = (datetime.now() - start_time).total_seconds()
    logger.info(f"=== Spine pipeline complete: {elapsed:.1f}s ===")

    return {
        "papers_found": total_found,
        "duplicates_removed": duplicates_removed,
        "papers_new": len(scored),
        "papers_included": len(top),
        "papers_starred": len(starred),
        "papers_unstarred": len(unstarred),
        "posted": bool(notion_url),
        "notion_url": notion_url,
        "elapsed_seconds": elapsed,
    }
