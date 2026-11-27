#!/bin/bash
# YouTube 語音轉文字工作站 - 公開域名啟動腳本

cd "$(dirname "$0")"

PORT=8000
HOST="127.0.0.1"

echo "=========================================================="
echo "  🎬 YouTube 語音轉文字工作站 (公開 HTTPS 域名模式)"
echo "=========================================================="

# 1. 檢查虛擬環境
if [ ! -d "venv" ]; then
    echo "正在建立 Python 虛擬環境..."
    python3 -m venv venv
    ./venv/bin/pip install -r requirements.txt
fi

# 2. 啟動後端 FastAPI
echo "正在啟動後端服務..."
./venv/bin/uvicorn app:app --host "${HOST}" --port "${PORT}" --reload > uvicorn.log 2>&1 &
UVICORN_PID=$!

sleep 2

# 3. 啟動 Cloudflare 公開域名通道
echo "正在建立全球加速公開 HTTPS 域名（無需 IP 地址）..."
./cloudflared tunnel --url "http://${HOST}:${PORT}" > cloudflared.log 2>&1 &
TUNNEL_PID=$!

echo "等待公開網址分配中..."
PUBLIC_URL=""
for i in {1..20}; do
    PUBLIC_URL=$(grep -o 'https://[-a-zA-Z0-9]*\.trycloudflare\.com' cloudflared.log | head -n 1)
    if [ -n "$PUBLIC_URL" ]; then
        break
    fi
    sleep 1
done

echo ""
echo "=========================================================="
if [ -n "$PUBLIC_URL" ]; then
    echo "  🎉 您的公開網站已經成功發布！"
    echo "  🌐 公開網址（免 IP、自動 HTTPS）："
    echo "     $PUBLIC_URL"
else
    echo "  正在連接中，請查看 cloudflared.log 獲取網址"
fi
echo "=========================================================="
echo "按 Ctrl+C 即可同時停止本地服務與公開域名"
echo ""

# 捕捉中斷訊號清理進程
trap "kill $UVICORN_PID $TUNNEL_PID 2>/dev/null; exit" SIGINT SIGTERM

wait
