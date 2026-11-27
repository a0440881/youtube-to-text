#!/bin/bash
# YouTube 語音轉文字工作站 啟動腳本

cd "$(dirname "$0")"

PORT=8000
HOST="127.0.0.1"

echo "====================================================="
echo "  🎬 YouTube 影片音訊轉文字本機工作站 (FastAPI)"
echo "====================================================="

# 檢查虛擬環境
if [ ! -d "venv" ]; then
    echo "正在建立 Python 虛擬環境..."
    python3 -m venv venv
    ./venv/bin/pip install -r requirements.txt
fi

echo "正在啟動伺服器：http://${HOST}:${PORT}"
echo "按 Ctrl+C 可停止伺服器"
echo "====================================================="

# 啟動 FastAPI 服務
./venv/bin/uvicorn app:app --host "${HOST}" --port "${PORT}" --reload
