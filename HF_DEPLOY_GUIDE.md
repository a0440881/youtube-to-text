# 🚀 Hugging Face Spaces 24 小時免費雲端部署指南

本指南將引導您將當前的 **YouTube 語音轉文字工作站** 部署至全球最大的 AI 託管平台 **Hugging Face Spaces**。
部署完成後，**即使 Mac 關機，網站依然 24 小時常駐運行，手機隨時皆可極速轉錄！**

---

## 🎁 雲端免費規格
- **費用**：**永久 100% 免費（完全不需要綁定信用卡）**
- **硬體**：2 核心 vCPU + **16 GB 記憶體 (RAM)** + 50 GB 儲存
- **網址**：自動分配獨立全球 HTTPS 網址（例如：`https://你的帳號-youtube-to-text.hf.space`）

---

## 📝 部署步驟（只需 3 分鐘）

### 第一步：註冊 / 登入 Hugging Face
1. 前往官網：[https://huggingface.co](https://huggingface.co)
2. 點擊右上角 **Sign Up**（若已有帳號請直接 **Log In**）。

---

### 第二步：建立新的 Space
1. 登入後，點擊右上角您的個人頭像，選擇 **+ New Space**（或直接訪問 [https://huggingface.co/new-space](https://huggingface.co/new-space)）。
2. 填寫 Space 資訊：
   - **Space name**：輸入您喜歡的名稱（例如 `yt-transcript` 或 `youtube-studio`）。
   - **License**：可選擇 `mit` 或留空。
   - **Select the Space SDK**：務必點選 **Docker**，下方選擇 **Blank**。
   - **Space hardware**：保持預設的 **CPU basic · 2 vCPU · 16 GB · Free**（免費版）。
   - **Privacy**：建議選擇 **Public**（公開，任何手機與朋友皆可直接連線）。
3. 點擊最下方 **Create Space** 按鈕。

---

### 第三步：上傳專案檔案（兩種方式二選一）

#### 🔹 方式 A：網頁瀏覽器直接拖曳上傳（推薦，最簡單）
1. 進入您剛建立的 Space 頁面，點選上方的 **Files**（或 **Files and versions**）分頁。
2. 點擊右上角 **Add file** 按鈕 ➜ 選擇 **Upload files**。
3. 將本機專案目錄 (`/Users/walongaoieong/Documents/gemini/`) 中的下列檔案與資料夾拖曳進去：
   - `Dockerfile`
   - `requirements.txt`
   - `app.py`
   - `db.py`
   - `summarizer.py`
   - `static/` 資料夾（內含 `index.html`）
   - `README.md`
4. 拖曳完畢後，在下方 Commit message 點擊 **Commit changes to main**。

---

#### 🔹 方式 B：透過 Git 指令一鍵推播（開發者推薦）
在您的 Mac 終端機執行：
```bash
cd /Users/walongaoieong/Documents/gemini

# 1. 初始化 git (若未初始化)
git init
git add Dockerfile requirements.txt app.py db.py summarizer.py static/ README.md .dockerignore
git commit -m "Deploy YouTube Transcriber to Hugging Face"

# 2. 加入 Hugging Face 遠端倉庫（請將 username 與 space-name 替換為您的）
git remote add hf https://huggingface.co/spaces/<你的HF帳號>/<你的Space名稱>

# 3. 推送上線
git push -u hf main
```
*(推播時若提示密碼，請使用 Hugging Face 後台 Settings -> Access Tokens 產生的 Write Token)*

---

### 第四步：自動建構與上線
1. 上傳完成後，Hugging Face 會自動辨識 `Dockerfile` 並開始編譯安裝環境（約需 2~3 分鐘）。
2. 當上方狀態由 **Building** 變為 **Running**（綠燈）時，即代表部署成功！
3. 點擊右上角的 **Embed this Space** ➜ 複製 **Direct URL**，即可得到專屬的 24 小時永久 HTTPS 網址！
   例如：`https://alexaikoaok-yt-transcript.hf.space`

---

## 👑 登入您的超級管理員帳號
在雲端網址開啟後：
- **帳號**：`alexaikoaok`
- **初始密碼**：`alexaikoaok`
- 同樣享有**無限次轉換（∞）**與全套管理後台權限！
