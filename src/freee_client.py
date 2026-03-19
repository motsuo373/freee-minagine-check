"""
freee 人事労務 API クライアント
OAuth2認証とトークン管理を行い、勤怠打刻APIを操作する
"""

import json
import logging
import os
import webbrowser
from datetime import datetime, date
from pathlib import Path
from urllib.parse import urlencode, urlparse, parse_qs

import httpx

logger = logging.getLogger(__name__)

FREEE_AUTH_URL = "https://accounts.secure.freee.co.jp/public_api/authorize"
FREEE_TOKEN_URL = "https://accounts.secure.freee.co.jp/public_api/token"
FREEE_API_BASE = "https://api.freee.co.jp/hr"


class FreeeTokenError(Exception):
    pass


class FreeeClient:
    def __init__(
        self,
        client_id: str,
        client_secret: str,
        redirect_uri: str,
        company_id: int,
        token_file_path: str = "/data/token.json",
    ):
        self.client_id = client_id
        self.client_secret = client_secret
        self.redirect_uri = redirect_uri
        self.company_id = company_id
        self.token_file_path = Path(token_file_path)
        self._token: dict | None = None
        self._load_token()

    def _load_token(self) -> None:
        """保存済みトークンを読み込む"""
        if self.token_file_path.exists():
            with open(self.token_file_path) as f:
                self._token = json.load(f)
            logger.debug("トークンを読み込みました: %s", self.token_file_path)

    def _save_token(self, token: dict) -> None:
        """トークンをファイルに保存する"""
        self.token_file_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.token_file_path, "w") as f:
            json.dump(token, f, indent=2)
        logger.debug("トークンを保存しました: %s", self.token_file_path)
        self._token = token

    def get_auth_url(self) -> str:
        """OAuth2認可URLを生成する"""
        params = {
            "response_type": "code",
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "prompt": "select_company",
        }
        return f"{FREEE_AUTH_URL}?{urlencode(params)}"

    def exchange_code_for_token(self, code: str) -> dict:
        """認可コードをアクセストークンに交換する"""
        response = httpx.post(
            FREEE_TOKEN_URL,
            data={
                "grant_type": "authorization_code",
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "code": code,
                "redirect_uri": self.redirect_uri,
            },
        )
        response.raise_for_status()
        token = response.json()
        self._save_token(token)
        return token

    def refresh_access_token(self) -> dict:
        """リフレッシュトークンを使ってアクセストークンを更新する"""
        if not self._token or "refresh_token" not in self._token:
            raise FreeeTokenError("リフレッシュトークンがありません。再認証してください。")

        response = httpx.post(
            FREEE_TOKEN_URL,
            data={
                "grant_type": "refresh_token",
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "refresh_token": self._token["refresh_token"],
            },
        )
        if response.status_code == 401:
            raise FreeeTokenError(
                "リフレッシュトークンが無効です。再認証（python -m src.auth）してください。"
            )
        response.raise_for_status()
        token = response.json()
        self._save_token(token)
        return token

    def _get_headers(self) -> dict:
        """認証ヘッダーを返す。必要に応じてトークンをリフレッシュする"""
        if not self._token:
            raise FreeeTokenError(
                "認証されていません。まず `docker compose run --rm freee-check python -m src.auth` を実行してください。"
            )
        return {
            "Authorization": f"Bearer {self._token['access_token']}",
            "Content-Type": "application/json",
        }

    def _request(self, method: str, path: str, **kwargs) -> dict:
        """APIリクエストを送信する。401の場合はトークンリフレッシュを試みる"""
        url = f"{FREEE_API_BASE}{path}"
        response = httpx.request(method, url, headers=self._get_headers(), follow_redirects=True, **kwargs)

        if response.status_code == 401:
            logger.info("アクセストークンの有効期限切れ。リフレッシュします...")
            self.refresh_access_token()
            response = httpx.request(method, url, headers=self._get_headers(), follow_redirects=True, **kwargs)

        if not response.is_success:
            logger.error("APIエラー %s %s: %s", response.status_code, url, response.text)
        response.raise_for_status()
        return response.json()

    def get_me(self) -> dict:
        """ログインユーザー情報を取得する"""
        return self._request("GET", "/api/v1/users/me")

    def get_employee_id(self) -> int:
        """ログインユーザーの従業員IDを取得する"""
        me = self.get_me()
        logger.info("get_me response: %s", me)
        # HR API: users/me のレスポンスから employee_id を取得
        companies = me.get("companies", me.get("user", {}).get("companies", []))
        for company in companies:
            cid = company.get("id") or company.get("company_id")
            if cid == self.company_id:
                eid = company.get("employee_id")
                if eid:
                    return eid
        raise ValueError(
            f"従業員IDが見つかりませんでした。"
            f"会社ID={self.company_id} に対応するエントリが見つかりません。"
            f"get_me レスポンス: {me}"
        )

    def get_work_record(self, employee_id: int, target_date: date) -> dict | None:
        """指定日の勤怠記録を取得する"""
        date_str = target_date.strftime("%Y-%m-%d")
        try:
            return self._request(
                "GET",
                f"/api/v1/employees/{employee_id}/work_records/{date_str}",
                params={"company_id": self.company_id},
            )
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 404:
                return None
            raise

    def create_or_update_work_record(
        self,
        employee_id: int,
        target_date: date,
        clock_in_at: datetime,
        clock_out_at: datetime,
    ) -> dict:
        """日次勤怠記録を作成または更新する"""
        date_str = target_date.strftime("%Y-%m-%d")
        # freee HR API の datetime フォーマット: "YYYY-MM-DD HH:MM:SS"
        clock_in_str = clock_in_at.strftime("%Y-%m-%d %H:%M:%S")
        clock_out_str = clock_out_at.strftime("%Y-%m-%d %H:%M:%S")

        existing = self.get_work_record(employee_id, target_date)
        if existing:
            logger.info("既存レコード: %s", existing)
            # work_record_segments が使われている場合はそちらで更新
            if "work_record_segments" in existing:
                payload = {
                    "company_id": self.company_id,
                    "break_records": existing.get("break_records", []),
                    "work_record_segments": [
                        {"clock_in_at": clock_in_str, "clock_out_at": clock_out_str}
                    ],
                }
            else:
                payload = {
                    "company_id": self.company_id,
                    "break_records": existing.get("break_records", []),
                    "clock_in_at": clock_in_str,
                    "clock_out_at": clock_out_str,
                }
            logger.info(
                "既存の勤怠記録を更新します: %s (出勤: %s, 退勤: %s)",
                date_str, clock_in_at, clock_out_at,
            )
            logger.info("PUTペイロード: %s", payload)
            return self._request(
                "PUT",
                f"/api/v1/employees/{employee_id}/work_records/{date_str}",
                json=payload,
            )
        else:
            payload = {
                "company_id": self.company_id,
                "break_records": [],
                "work_record_segments": [
                    {"clock_in_at": clock_in_str, "clock_out_at": clock_out_str}
                ],
            }
            logger.info(
                "新規勤怠記録を作成します: %s (出勤: %s, 退勤: %s)",
                date_str, clock_in_at, clock_out_at,
            )
            return self._request(
                "POST",
                f"/api/v1/employees/{employee_id}/work_records/{date_str}",
                json=payload,
            )

    def clock_in(self, employee_id: int, base_date: date) -> dict:
        """出勤打刻を行う"""
        return self._request(
            "POST",
            f"/api/v1/employees/{employee_id}/time_clocks",
            json={
                "company_id": self.company_id,
                "type": "clock_in",
                "base_date": base_date.strftime("%Y-%m-%d"),
            },
        )

    def clock_out(self, employee_id: int, base_date: date) -> dict:
        """退勤打刻を行う"""
        return self._request(
            "POST",
            f"/api/v1/employees/{employee_id}/time_clocks",
            json={
                "company_id": self.company_id,
                "type": "clock_out",
                "base_date": base_date.strftime("%Y-%m-%d"),
            },
        )
