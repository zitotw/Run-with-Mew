# 驗收方式

在Mac上準備Python 3.12至3.14、Node.js 18以上和獨立虛擬環境。從原始碼根目錄執行下列命令。

    python3 -m venv .venv
    . .venv/bin/activate
    python -m pip install --only-binary=:all: --require-hashes -r server/garmin.lock
    python -m pip install --only-binary=:all: -r scripts/dev-requirements.txt
    python scripts/check.py

檢查涵蓋語法、Ruff、YAML、發布限制、文件連結、打包內容、單元與安裝測試。失敗時以非零狀態結束。用 --build-only 單獨檢查及打包。測試既有候選ZIP時設定 CANDIDATE_SHA256 並用 --test-candidate。

以已核對的前版ZIP絕對路徑設定 MEW_PREVIOUS_ZIP 可驗證真實v0.9.20升級。未提供時用舊版號模擬，另有v0.8.5格式樣本。測試使用暫存HOME和合成資料，核對跑者紀錄、其他註冊、跨平台讀寫、重裝和移除。只有Mac已有ChatGPT內建Codex CLI時才執行該CLI註冊測試。其餘環境仍會啟動三個套件入口並透過MCP通訊。

## 對話驗收

[test/scenarios.json](../test/scenarios.json) 逐題列出提問、關鍵工具、必要參數與回覆判準。自動測試重播參考呼叫並檢查實際狀態。真實模型是否選對工具要另測。

在乾淨環境為各平台分別測試。使用合成跑者和模擬Garmin。預設週四有一堂已排入行事曆的輕鬆跑，週五為空，昨天未同步，沒有手錶收件證據。每題重設基準狀態，只送出request。

1. 核對工具、參數、本機資料、模擬遠端寫入與回覆。允許必要的背景查詢，不能增加額外寫入。
2. 以去識別化的觀察結果建立本機JSON記錄。每平台每題各三次，trial為1到3。確認回覆符合rubric後才設reviewed為true。不要保留對話內容、帳號或軌跡。
3. 執行 python scripts/grade.py 記錄檔路徑。缺項、重複、未審核、錯誤工具或額外寫入會失敗。結果應註明平台、模型、版本及日期。未跑的測試列為待驗證。

    [{"id":"preview","host":"claude","trial":1,"calls":[{"tool":"plan_preview","args":{}}],"plan_changed":false,"remote_changed":false,"reviewed":true}]

單筆範例只說明格式。真實帳號及手錶測試須另行授權，手錶收件由跑者確認。

## 定期複查

每月1日重新檢查文件連結、發布限制及安裝包界線。超過90天未複查時提示維護者。依mew-development查驗產品決策、程式、情境與說明，完成實質審查後更新 [複查日期](last-review.txt)。
