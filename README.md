# freee-check

MINAGINE（ミナジン）のPCログをスクレイピングし、freee人事労務の勤怠記録に自動同期するツール。
Claude Code の `Stop` hook と連携し、毎日最初のセッション終了時に前日分を自動同期する。

## アーキテクチャ

```
Claude Code (Stop hook)
    └─► docker compose run freee-check
            ├─ MinagineScraper (Playwright)
            │       └─ https://tm.minagine.net にログイン → PCログ取得
            └─ FreeeClient (httpx)
                    └─ freee 人事労務 API → 勤怠記録を登録/更新
```

## 事前準備

### 1. freee アプリの作成

1. [freee アプリストア](https://app.secure.freee.co.jp/developers/applications) にアクセス
2. 「新しいアプリを作成」をクリック
3. 以下の設定でアプリを作成:
   - **コールバックURL**: `urn:ietf:wg:oauth:2.0:oob`（OOB形式）
4. 発行された **Client ID** と **Client Secret** を控える

### 2. freee 会社IDの確認

freee 管理画面にログインし、URLの `companies/XXXXXXX` の数字部分が会社ID。

### 3. Docker のインストール

[Docker Desktop](https://www.docker.com/products/docker-desktop/) をインストール済みであること。

## セットアップ

### 1. 環境変数の設定

```bash
cp .env.example .env
```

`.env` を編集して各値を設定する:

```env
# freee API設定
FREEE_CLIENT_ID=your_client_id_here
FREEE_CLIENT_SECRET=your_client_secret_here
FREEE_COMPANY_ID=1234567

# ミナジン認証情報
MINAGINE_DOMAIN=your_company.example.com
MINAGINE_LOGIN_ID=yamada.taro
MINAGINE_PASSWORD=your_password_here
```

### 2. Dockerイメージのビルド

```bash
docker compose build
```

### 3. freee 初回認証（OAuth2）

**初回のみ**実行してアクセストークンを取得・保存する:

```bash
docker compose run --rm auth
```

表示されたURLをブラウザで開いてfreeeにログインし、認可コードをターミナルに貼り付ける。
成功すると `data/token.json` にトークンが保存される（以降は自動更新）。

### 4. 動作確認（dry-run）

```bash
# freeeへの書き込みなしで動作確認
docker compose run --rm freee-check python -m src.sync --dry-run
```

### 5. 手動同期の実行

```bash
# 前日分を同期（デフォルト）
docker compose run --rm freee-check

# 特定の日付を同期
docker compose run --rm freee-check python -m src.sync --date 2026-03-18

# 直近6日分を同期（今日 + 5日前まで）
docker compose run --rm freee-check python -m src.sync --days 5

# 今日すでに同期済みでも強制実行
docker compose run --rm freee-check python -m src.sync --force
```

## Claude Code Hook の設定

Claude Code の `Stop` hook に設定することで、毎日最初のセッション終了時に前日分を自動同期する。
（今日すでに同期済みの場合はスキップされる）

### プロジェクトローカルの設定（`.claude/settings.json`）

このリポジトリには `.claude/settings.json` が含まれており、フルパスを自分の環境に合わせて変更するだけで使える:

```json
{
  "hooks": {
    "Stop": [
      {
        "matcher": "",
        "hooks": [
          {
            "type": "command",
            "command": "cd /path/to/freee-check && docker compose run --rm freee-check python -m src.sync 2>&1 | logger -t freee-check"
          }
        ]
      }
    ]
  }
}
```

`/path/to/freee-check` を実際のリポジトリのフルパスに変更すること。

### グローバル設定（`~/.claude/settings.json`）

他のプロジェクトでも動作させたい場合は、グローバル設定に追加する:

```bash
# グローバル設定を編集
claude settings
```

`Stop` hooks セクションに上記の設定を追加する。

## ファイル構成

```
freee-check/
├── src/
│   ├── __init__.py
│   ├── auth.py              # freee OAuth2 初回認証
│   ├── freee_client.py      # freee 人事労務 API クライアント
│   ├── minagine_scraper.py  # MINAGINE スクレイパー（Playwright）
│   └── sync.py              # 同期メインスクリプト
├── .claude/
│   └── settings.json        # Claude Code hooks 設定
├── data/                    # トークン保存ディレクトリ（.gitignore済み）
├── .env                     # 環境変数（.gitignore済み）
├── .env.example             # 環境変数テンプレート
├── .gitignore
├── docker-compose.yml
├── Dockerfile
├── requirements.txt
└── README.md
```

## 環境変数リファレンス

| 変数名                | 必須 | 説明                                                                     |
| --------------------- | ---- | ------------------------------------------------------------------------ |
| `FREEE_CLIENT_ID`     | ✅   | freee アプリの Client ID                                                 |
| `FREEE_CLIENT_SECRET` | ✅   | freee アプリの Client Secret                                             |
| `FREEE_COMPANY_ID`    | ✅   | freee の会社ID                                                           |
| `FREEE_REDIRECT_URI`  | -    | OAuthリダイレクトURI（デフォルト: `urn:ietf:wg:oauth:2.0:oob`）          |
| `FREEE_EMPLOYEE_ID`   | -    | 従業員ID（省略時はAPIで自動取得）                                        |
| `MINAGINE_DOMAIN`     | ✅   | ミナジンの契約主ドメイン                                                 |
| `MINAGINE_LOGIN_ID`   | ✅   | ミナジンのログインID                                                     |
| `MINAGINE_PASSWORD`   | ✅   | ミナジンのパスワード                                                     |
| `SYNC_DAYS_BACK`      | -    | 今日から何日前まで遡って同期するか（デフォルト: `1` = 今日+昨日の2日分） |
| `LOG_LEVEL`           | -    | ログレベル（デフォルト: `INFO`）                                         |
| `TOKEN_FILE_PATH`     | -    | トークン保存パス（デフォルト: `/data/token.json`）                       |

## トラブルシューティング

### freeeトークンが失効した場合

```bash
# 再認証
docker compose run --rm auth
```

リフレッシュトークンの有効期限は90日。期限内はアクセストークンの自動更新が行われる。

### ミナジンのスクレイピングが失敗する場合

ミナジンのUI変更によりセレクタが変わった可能性がある。
`src/minagine_scraper.py` の `_parse_pclog_table` メソッドのセレクタを更新すること。

ヘッドレスモードをオフにしてデバッグする場合:

```python
# docker-compose.yml を一時的に変更して
# MinagineScraper(headless=False) に設定
```

### 同期済みフラグのリセット

```bash
rm data/last_sync.json
```

## 注意事項

- freee APIのアクセストークン有効期限は6時間。自動リフレッシュが組み込まれている。
- 土日のPCログは自動スキップされる。
- `data/` ディレクトリには認証トークンが含まれるため `.gitignore` で除外されている。

## ライセンス

[MIT License](LICENSE)
