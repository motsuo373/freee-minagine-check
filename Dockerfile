FROM python:3.12-slim

WORKDIR /app

# 依存パッケージのインストール
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Playwrightブラウザとシステム依存パッケージのインストール
RUN playwright install chromium && playwright install-deps chromium

# ソースコードをコピー
COPY src/ ./src/

# データディレクトリの作成（トークン保存用）
RUN mkdir -p /data

# デフォルトコマンド（同期バッチ実行）
CMD ["python", "-m", "src.sync"]
