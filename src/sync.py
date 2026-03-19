"""
ミナジン → freee 勤怠同期メインスクリプト

PCログ（ミナジン）の出退勤データを取得し、freeeの勤怠記録として登録する。
"""

import json
import logging
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from src.freee_client import FreeeClient, FreeeTokenError
from src.minagine_scraper import MinagineScraper

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

LAST_SYNC_FILE = Path(os.environ.get("TOKEN_FILE_PATH", "/data/token.json")).parent / "last_sync.json"


def is_already_synced_today() -> bool:
    """今日すでに同期済みかチェックする（重複実行防止）"""
    if not LAST_SYNC_FILE.exists():
        return False
    try:
        with open(LAST_SYNC_FILE) as f:
            data = json.load(f)
        last_sync_date = data.get("last_sync_date")
        return last_sync_date == date.today().isoformat()
    except Exception:
        return False


def mark_synced_today() -> None:
    """今日の同期完了を記録する"""
    LAST_SYNC_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(LAST_SYNC_FILE, "w") as f:
        json.dump(
            {
                "last_sync_date": date.today().isoformat(),
                "last_sync_at": datetime.now().isoformat(),
            },
            f,
            indent=2,
        )


def build_freee_client() -> FreeeClient:
    """環境変数からfreeeクライアントを構築する"""
    required = {
        "FREEE_CLIENT_ID": os.environ.get("FREEE_CLIENT_ID"),
        "FREEE_CLIENT_SECRET": os.environ.get("FREEE_CLIENT_SECRET"),
        "FREEE_COMPANY_ID": os.environ.get("FREEE_COMPANY_ID"),
    }
    missing = [k for k, v in required.items() if not v]
    if missing:
        raise EnvironmentError(
            f"必須環境変数が設定されていません: {', '.join(missing)}\n"
            ".env ファイルを確認してください。"
        )

    return FreeeClient(
        client_id=required["FREEE_CLIENT_ID"],
        client_secret=required["FREEE_CLIENT_SECRET"],
        redirect_uri=os.environ.get("FREEE_REDIRECT_URI", "urn:ietf:wg:oauth:2.0:oob"),
        company_id=int(required["FREEE_COMPANY_ID"]),
        token_file_path=os.environ.get("TOKEN_FILE_PATH", "/data/token.json"),
    )


def build_minagine_scraper() -> MinagineScraper:
    """環境変数からミナジンスクレイパーを構築する"""
    required = {
        "MINAGINE_DOMAIN": os.environ.get("MINAGINE_DOMAIN"),
        "MINAGINE_LOGIN_ID": os.environ.get("MINAGINE_LOGIN_ID"),
        "MINAGINE_PASSWORD": os.environ.get("MINAGINE_PASSWORD"),
    }
    missing = [k for k, v in required.items() if not v]
    if missing:
        raise EnvironmentError(
            f"必須環境変数が設定されていません: {', '.join(missing)}\n"
            ".env ファイルを確認してください。"
        )

    return MinagineScraper(
        domain=required["MINAGINE_DOMAIN"],
        login_id=required["MINAGINE_LOGIN_ID"],
        password=required["MINAGINE_PASSWORD"],
        headless=True,
    )


def sync_date(
    freee: FreeeClient,
    scraper: MinagineScraper,
    target_date: date,
    employee_id: int,
    dry_run: bool = False,
) -> bool:
    """指定日の勤怠データを同期する。成功時はTrue、スキップ時はFalseを返す"""
    logger.info("=== %s の同期を開始します ===", target_date.isoformat())

    # 土日はスキップ（weekday: 0=月 ... 6=日）
    if target_date.weekday() >= 5:
        logger.info("土日のためスキップします: %s", target_date.isoformat())
        return False

    # ミナジンからPCログ取得
    attendance = scraper.get_attendance(target_date)

    if attendance.clock_in_at is None and attendance.clock_out_at is None:
        logger.warning("PCログが見つかりませんでした: %s", target_date.isoformat())
        return False

    if attendance.clock_in_at is None:
        logger.warning("出勤時刻が取得できませんでした: %s", target_date.isoformat())
        return False

    if attendance.clock_out_at is None:
        logger.warning("退勤時刻が取得できませんでした: %s", target_date.isoformat())
        return False

    logger.info(
        "PCログ取得完了: 出勤=%s, 退勤=%s",
        attendance.clock_in_at.strftime("%H:%M"),
        attendance.clock_out_at.strftime("%H:%M"),
    )

    if dry_run:
        logger.info("[DRY RUN] freeeへの書き込みをスキップします")
        return True

    # freeeに勤怠記録を登録
    freee.create_or_update_work_record(
        employee_id=employee_id,
        target_date=target_date,
        clock_in_at=attendance.clock_in_at,
        clock_out_at=attendance.clock_out_at,
    )
    logger.info("freeeへの登録が完了しました: %s", target_date.isoformat())
    return True


def main() -> None:
    """メイン処理"""
    import argparse

    parser = argparse.ArgumentParser(
        description="ミナジンのPCログをfreeeの勤怠記録に同期します"
    )
    parser.add_argument(
        "--date",
        type=lambda s: datetime.strptime(s, "%Y-%m-%d").date(),
        help="同期する日付 (YYYY-MM-DD)。省略時は環境変数 SYNC_DAYS_BACK 日前",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=None,
        help="今日から何日前まで遡って同期するか（デフォルト: SYNC_DAYS_BACK環境変数）",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="freeeへの書き込みを行わずに動作確認する",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="今日すでに同期済みでも強制実行する",
    )
    args = parser.parse_args()

    # 今日すでに同期済みかチェック（--date や --force が指定された場合はスキップしない）
    if not args.date and not args.force and not args.dry_run:
        if is_already_synced_today():
            logger.info("今日はすでに同期済みです。スキップします（--force で強制実行できます）")
            sys.exit(0)

    try:
        freee = build_freee_client()
        scraper = build_minagine_scraper()
    except EnvironmentError as e:
        logger.error(e)
        sys.exit(1)

    try:
        # 従業員IDの取得
        employee_id_env = os.environ.get("FREEE_EMPLOYEE_ID")
        if employee_id_env:
            employee_id = int(employee_id_env)
            logger.info("環境変数から従業員IDを使用: %d", employee_id)
        else:
            employee_id = freee.get_employee_id()
            logger.info("APIから従業員IDを取得: %d", employee_id)
    except FreeeTokenError as e:
        logger.error(e)
        sys.exit(1)

    # 同期対象日付を決定
    if args.date:
        target_dates = [args.date]
    else:
        days_back = args.days or int(os.environ.get("SYNC_DAYS_BACK", "1"))
        today = date.today()
        # 今日(0)と昨日以前(1〜days_back)を含める
        target_dates = [today - timedelta(days=i) for i in range(0, days_back + 1)]

    # 同期実行
    success_count = 0
    for target_date in target_dates:
        try:
            synced = sync_date(
                freee=freee,
                scraper=scraper,
                target_date=target_date,
                employee_id=employee_id,
                dry_run=args.dry_run,
            )
            if synced:
                success_count += 1
        except Exception as e:
            logger.error("%s の同期中にエラーが発生しました: %s", target_date.isoformat(), e)

    # 同期完了を記録（dry-runの場合は記録しない）
    if not args.dry_run and not args.date:
        mark_synced_today()

    logger.info("=== 同期完了: %d/%d 件 ===", success_count, len(target_dates))


if __name__ == "__main__":
    main()
