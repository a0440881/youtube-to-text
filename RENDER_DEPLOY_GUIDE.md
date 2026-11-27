# 🚀 Render.com + Groq 免費 24 小時雲端部署手冊

本方案讓您的網站達到：
- **100% 永久免費（完全不需要信用卡）**
- **Mac 關機依然 24 小時雲端運行**
- **接入 Groq 免費極速 Whisper Large V3 引擎（轉錄速度提升 20 倍，10 分鐘音訊 3 秒完成）**

---

## 🎁 準備工作一：免費領取 Groq API Key（只需 10 秒）
1. 前往 Groq 控制台：[https://console.groq.com/keys](https://console.groq.com/keys)
2. 點擊 **Login with Google**（直接用 Google 帳號登入，**免填信用卡**）。
3. 點擊 **Create API Key** 按鈕。
4. 輸入名稱（例如 `yt-transcript`），點擊建立。
5. 複製生成的 Key（以 `gsk_` 開頭），妥善保留。

---

## 🚀 準備工作二：部署到 Render.com（100% 免費）

### 步驟 1：註冊 Render
1. 前往官網：[https://render.com](https://render.com)
2. 點擊右上角 **Sign Up**，使用 **GitHub** 或 **Google** 帳號登入（**完全不需要綁定信用卡**）。

---

### 步驟 2：將專案上傳至 GitHub（公開或私人皆可）
如果您還沒有把程式碼放上 GitHub，請在 Mac 終端機執行：
```bash
cd /Users/walongaoieong/Documents/gemini

# 初始化 git
git init
git add .
git commit -m "Deploy YouTube to Text Studio"

# 建立 GitHub 倉庫並推送（您可以在 github.com 點 New Repository 建立）
git remote add origin https://github.com/<您的GitHub用戶名>/<您的倉庫名>.git
git branch -M main
git push -u origin main
```

---

### 步驟 3：在 Render 上建立 Web Service
1. 登入 Render 後，在儀表板點擊右上角 **New +** ➜ 選擇 **Web Service**。
2. 選擇 **Build and deploy from a Git repository** ➜ 點擊 **Next**。
3. 連接您剛剛建立的 GitHub 倉庫，點擊 **Connect**。
4. 填寫設定：
   - **Name**：輸入專案名稱（例如 `youtube-to-text`，這會成為您的免費網址一部分）。
   - **Language**：選擇 `Python 3`。
   - **Region**：保持預設（例如 Oregon 或 Singapore）。
   - **Branch**：`main`
   - **Build Command**：`pip install -r requirements.txt`
   - **Start Command**：`uvicorn app:app --host 0.0.0.0 --port $PORT`
   - **Instance Type**：選擇 **Free**（$0/month）。
5. **加入環境變數（可選，推薦）**：
   - 點擊下方 **Environment Variables** ➜ **Add Environment Variable**：
     - **Key**：`GROQ_API_KEY`
     - **Value**：貼上您在準備工作一獲得的 `gsk_...` 密鑰。
6. 點擊最下方 **Create Web Service**！

---

### 步驟 4：自動雲端建構與上線
1. Render 會自動抓取程式碼、安裝依賴，約需 2~3 分鐘。
2. 完成後，畫面左上方會顯示綠色 **Live** 標記，並提供一組正式的專屬 HTTPS 網址：
   👉 `https://你的專案名稱.onrender.com`
3. 點擊該網址即可開啟網站！

---

### 👑 管理員身分與後台隨時變更 Groq Key
- 登入帳號：`alexaikoaok` / 密碼：`alexaikoaok`
- 即使部屬時沒有填環境變數，您也可以隨時在網站右上角點擊 **👑 管理後台** ➜ **⚙️ 系統設定與磁碟** ➜ 在「**Groq 雲端極速 Whisper 加速**」中隨時輸入或更換 API Key！
