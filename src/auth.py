"""
freee OAuth2 初回認証スクリプト

初回のみこのスクリプトを実行してアクセストークンを取得・保存する。
以降の実行では保存済みのリフレッシュトークンが自動使用される。
"""

import logging
import os
import sys

from dotenv import load_dotenv

load_dotenv()

from src.freee_client import FreeeClient

logging.basicConfig(
    level="INFO",
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


def main() -> None:
    required = {
        "FREEE_CLIENT_ID": os.environ.get("FREEE_CLIENT_ID"),
        "FREEE_CLIENT_SECRET": os.environ.get("FREEE_CLIENT_SECRET"),
        "FREEE_COMPANY_ID": os.environ.get("FREEE_COMPANY_ID"),
    }
    placeholders = {"your_client_id_here", "your_client_secret_here", "your_company_id_here"}
    missing = [k for k, v in required.items() if not v or v in placeholders]
    if missing:
        print(f"エラー: 必須環境変数が未設定です: {', '.join(missing)}")
        print(".env ファイルを確認してください（プレースホルダーを実際の値に置き換えてください）。")
        sys.exit(1)

    try:
        company_id = int(required["FREEE_COMPANY_ID"])
    except ValueError:
        print(f"エラー: FREEE_COMPANY_ID は数値で指定してください（現在の値: {required['FREEE_COMPANY_ID']}）")
        sys.exit(1)

    client = FreeeClient(
        client_id=required["FREEE_CLIENT_ID"],
        client_secret=required["FREEE_CLIENT_SECRET"],
        redirect_uri=os.environ.get("FREEE_REDIRECT_URI", "urn:ietf:wg:oauth:2.0:oob"),
        company_id=company_id,
        token_file_path=os.environ.get("TOKEN_FILE_PATH", "/data/token.json"),
    )

    auth_url = client.get_auth_url()
    print("\n" + "=" * 60)
    print("【freee OAuth2 初回認証】")
    print("=" * 60)
    print("\n以下のURLをブラウザで開いてfreeeにログインし、")
    print("表示された認可コードをコピーしてください。\n")
    print(f"  {auth_url}\n")
    print("=" * 60)

    code = input("\n認可コードを入力してください: ").strip()
    if not code:
        print("認可コードが入力されませんでした。")
        sys.exit(1)

    try:
        token = client.exchange_code_for_token(code)
        print("\n認証成功！トークンを保存しました。")
        print(f"  保存先: {client.token_file_path}")

        # 接続確認
        try:
            me = client.get_me()
            user = me.get("user", {})
            print(f"\n接続確認: {user.get('display_name', 'N/A')} さんとして認証されました。")
        except Exception as e:
            print(f"\n警告: 接続確認に失敗しましたが、トークンは保存済みです。")
            print(f"  詳細: {e}")
            print(f"  freee 人事労務 API のスコープ設定を確認してください。")
        print("これ以降の実行ではリフレッシュトークンが自動使用されます。")
    except Exception as e:
        print(f"\n認証エラー: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
