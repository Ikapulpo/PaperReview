"""CLI interface for the spine paper review system.

Usage:
  python -m src.spine_cli run                今すぐ実行 (PubMed検索 + Notion投稿)
  python -m src.spine_cli run --days 14      過去14日間の論文を検索
  python -m src.spine_cli run --no-notion    Notion投稿なしで検索のみ
  python -m src.spine_cli verify             Notion接続テスト
"""

import argparse
import logging
import sys


def setup_logging(verbose: bool = False):
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def cmd_run(args):
    """Run the spine paper review pipeline once."""
    from src.spine.pipeline import execute_spine_pipeline
    result = execute_spine_pipeline(
        days=args.days,
        max_papers=args.max_papers,
        post_to_notion=not args.no_notion,
    )
    if result["papers_found"] == 0:
        print("\n論文が見つかりませんでした。検索期間を広げてみてください (--days)")


def cmd_verify(args):
    """Verify Notion integration for the spine database."""
    from src.spine.notion_client import SpineNotionClient
    try:
        client = SpineNotionClient()
        if client.verify_connection():
            print("✓ Notion接続成功（週刊スパイン）")
        else:
            print("✗ Notion接続失敗")
            sys.exit(1)
    except ValueError as e:
        print(f"✗ 設定エラー: {e}")
        sys.exit(1)


def main():
    parser = argparse.ArgumentParser(
        description="週刊スパイン - 脊椎論文の自動レビューシステム",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""\
使用例:
  python -m src.spine_cli run                今すぐ実行 (PubMed検索 + Notion投稿)
  python -m src.spine_cli run --days 14      過去14日間の論文を検索
  python -m src.spine_cli run --no-notion    Notion投稿なしで検索のみ
  python -m src.spine_cli verify             Notion接続テスト
""",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="詳細ログ出力")

    subparsers = parser.add_subparsers(dest="command", help="コマンド")

    # run
    p_run = subparsers.add_parser("run", help="脊椎論文レビューを実行")
    p_run.add_argument("--days", type=int, default=7, help="検索日数 (デフォルト: 7)")
    p_run.add_argument("--max-papers", type=int, default=30, help="最大表示論文数 (デフォルト: 30)")
    p_run.add_argument("--no-notion", action="store_true", help="Notion投稿をスキップ")
    p_run.set_defaults(func=cmd_run)

    # verify
    p_verify = subparsers.add_parser("verify", help="Notion接続テスト")
    p_verify.set_defaults(func=cmd_verify)

    args = parser.parse_args()
    setup_logging(args.verbose)

    if not args.command:
        parser.print_help()
        sys.exit(0)

    args.func(args)


if __name__ == "__main__":
    main()
