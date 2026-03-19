"""
MINAGINE（ミナジン）勤怠管理システム スクレイパー
Playwrightを使ってログインし、勤怠シート（自己）から出退勤時刻を取得する
"""

import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

logger = logging.getLogger(__name__)

MINAGINE_LOGIN_URL = "https://tm.minagine.net/index.html"
MINAGINE_ATTENDANCE_URL = "https://tm.minagine.net/work/wrktimemngmntshtself/sht"
SCREENSHOT_DIR = Path("/data/minagine_debug")


@dataclass
class DailyAttendance:
    """1日の出退勤サマリ"""

    target_date: date
    clock_in_at: datetime | None
    clock_out_at: datetime | None


class MinagineScraper:
    def __init__(
        self,
        domain: str,
        login_id: str,
        password: str,
        headless: bool = True,
    ):
        self.domain = domain
        self.login_id = login_id
        self.password = password
        self.headless = headless

    def _save_screenshot(self, page: Page, name: str) -> None:
        """デバッグ用スクリーンショットを保存する"""
        try:
            SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
            path = SCREENSHOT_DIR / f"{name}.png"
            page.screenshot(path=str(path), full_page=True)
            logger.info("スクリーンショット保存: %s", path)
        except Exception as e:
            logger.debug("スクリーンショット保存失敗: %s", e)

    def _login(self, page: Page) -> None:
        """ミナジンにログインする"""
        logger.info("ミナジンにログイン中: %s", MINAGINE_LOGIN_URL)
        page.goto(MINAGINE_LOGIN_URL, timeout=60000)
        page.wait_for_load_state("networkidle", timeout=60000)

        self._save_screenshot(page, "01_login_page")
        logger.info("ログインページタイトル: %s", page.title())
        logger.info("ログインページURL: %s", page.url)

        # フォームが表示されるまで待つ
        page.wait_for_selector("#user_cntrctr_dmn", timeout=10000)

        # 契約主ドメイン入力
        page.fill("#user_cntrctr_dmn", self.domain)
        # ログインID入力
        page.fill("#user_login", self.login_id)
        # パスワード入力
        page.fill("#user_password", self.password)

        self._save_screenshot(page, "02_login_filled")

        # ログインボタンクリック
        page.click('input[type="submit"], button[type="submit"]')
        page.wait_for_load_state("domcontentloaded", timeout=60000)

        self._save_screenshot(page, "03_after_login")
        logger.info("ログイン後URL: %s", page.url)

    def _navigate_to_attendance(self, page: Page, target_date: date) -> None:
        """勤怠シート画面に移動する"""
        year = target_date.year
        month = target_date.month
        url = f"{MINAGINE_ATTENDANCE_URL}?year={year}&month={month:02d}"
        logger.info("勤怠シートに移動: %s", url)
        page.goto(url, timeout=60000)
        page.wait_for_load_state("domcontentloaded", timeout=60000)
        self._save_screenshot(page, f"04_attendance_{year}{month:02d}")
        logger.info("勤怠シートURL: %s", page.url)
        # ページのHTMLをファイルに保存（デバッグ用）
        html = page.content()
        html_path = SCREENSHOT_DIR / f"attendance_{year}{month:02d}.html"
        SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
        html_path.write_text(html, encoding="utf-8")
        logger.info("勤怠シートHTML保存: %s", html_path)

    def _parse_attendance_table(self, page: Page, target_date: date) -> DailyAttendance:
        """hidden inputから指定日の出退勤時刻を取得する"""
        date_str = target_date.strftime("%Y%m%d")

        # model_{N}_wrk_day = YYYYMMDD のinputを全て検索してインデックスを特定
        wrk_day_inputs = page.query_selector_all("input[id*='_wrk_day']")
        target_index = None
        for inp in wrk_day_inputs:
            if inp.get_attribute("value") == date_str:
                id_ = inp.get_attribute("id")
                # id: model_17_wrk_day → index=17
                parts = id_.split("_")
                if len(parts) >= 2:
                    try:
                        target_index = int(parts[1])
                    except ValueError:
                        continue
                break

        if target_index is None:
            logger.warning("%s のデータが見つかりませんでした (wrk_day=%s)", target_date, date_str)
            return DailyAttendance(target_date=target_date, clock_in_at=None, clock_out_at=None)

        # 出退勤時刻を取得（HHMM形式）
        start_el = page.query_selector(f"#model_{target_index}_wrk_strt_rcrd_time")
        end_el = page.query_selector(f"#model_{target_index}_wrk_end_rcrd_time")

        start_val = start_el.get_attribute("value") if start_el else ""
        end_val = end_el.get_attribute("value") if end_el else ""

        logger.info("index=%d 出勤raw=%s 退勤raw=%s", target_index, start_val, end_val)

        clock_in_at = self._parse_hhmm(start_val, target_date)
        clock_out_at = self._parse_hhmm(end_val, target_date)

        return DailyAttendance(
            target_date=target_date,
            clock_in_at=clock_in_at,
            clock_out_at=clock_out_at,
        )

    def _parse_hhmm(self, hhmm: str, target_date: date) -> datetime | None:
        """HHMM形式の文字列をdatetimeに変換する"""
        hhmm = (hhmm or "").strip()
        if len(hhmm) != 4 or not hhmm.isdigit():
            return None
        try:
            h, m = int(hhmm[:2]), int(hhmm[2:])
            return datetime(target_date.year, target_date.month, target_date.day, h, m)
        except ValueError:
            return None

    def get_attendance(self, target_date: date) -> DailyAttendance:
        """指定日の出退勤情報をミナジンから取得する"""
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=self.headless)
            context = browser.new_context(
                locale="ja-JP",
                timezone_id="Asia/Tokyo",
            )
            page = context.new_page()

            try:
                self._login(page)
                self._navigate_to_attendance(page, target_date)
                attendance = self._parse_attendance_table(page, target_date)
                logger.info(
                    "出勤: %s, 退勤: %s",
                    attendance.clock_in_at,
                    attendance.clock_out_at,
                )
                return attendance
            except Exception as e:
                self._save_screenshot(page, "error")
                raise
            finally:
                browser.close()
