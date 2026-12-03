# 出圖工作台（Ad Studio）

客戶填單 → 自動產出五張 1080×1080 廣告圖＋文案 → 平台上下載。

## 架構
- `server.py`：Python 標準庫 HTTP 服務（無框架），負責收單、排隊、呼叫出圖、回傳結果。
- `static/index.html`：單頁前端（原生 JS），表單、進度、成品牆、文案過審掃描。
- `jobs/<order_id>/`：每張工單的成品。`uploads/`：上傳的產品照。

## 本機執行
```
python3 server.py            # http://127.0.0.1:8090
```

## 部署
```
docker build -t ad-studio .
docker run -p 8090:8090 ad-studio
```
放到 Render / Fly / 自己的 VM 都可以，只需要開放一個 port。

## 出圖引擎
目前 `server.py` 的 `run_job()` 是呼叫 GenTeam 環境內的 `de image` 指令。
搬到外部主機時，把該處換成自己的影像 API（OpenAI Images / Gemini / Flux），
介面維持「吃 prompt、吐圖片檔案路徑」即可，其餘程式不用動。

## 已知限制
- 產品照必填才不會走樣（AI 只會做「類似款」）。
- 一次五張，每張約 30–60 秒，整單約 3–5 分鐘。
- 圖片尺寸統一 1080×1080（正方形，FB 動態）。

## 兩種出圖模式（ENGINE）
- `ENGINE=local`（預設）：伺服器自己呼叫出圖工具，適合我這邊的沙箱。
- `ENGINE=queue`：只收單，把工單寫進 `queue/<id>.json`，等外部（Spark）出完圖後回填：
  ```
  POST /api/deliver/<order_id>
  {"items":[{"index":0,"title":"...","subtitle":"...","post":"...","cta":"...","imageDataUrl":"data:image/png;base64,..."}]}
  ```
  回填後前端自動顯示成品。這是「平台收單、出圖在我這邊」的接法，品質不會掉。
