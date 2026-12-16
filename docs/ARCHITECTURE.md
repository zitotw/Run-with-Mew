# 程式架構

## 對話與資料流

三個入口由同一份ZIP啟動本機MCP。Node.js的 `server/main.cjs` 驗證請求並依平台組合 `prompts.json`。個人訓練工具結構在 `training.cjs`，虛構示範由 `coach.cjs` 處理。修改工具介面時同時核對Python分派和舊客戶端的相容性。

`garmin.cjs` 選擇支援的Python並啟動隔離程序。登入由 `garmin.py` 處理。個人操作由 `runner.py` 分派到下列模組。

| 責任 | 檔案 |
| --- | --- |
| 跑者狀態、版本與草稿 | personal.py、storage.py |
| Garmin活動、分圈、FIT和心率 | activity_sync.py、run_analysis.py、point_samples.py |
| 計畫配對、回顧與趨勢 | calendar_review.py、insights.py |
| 資料來源與閱讀紀錄 | references.py、research_terms.json |
| 待發布佇列、外部寫入與核對 | publication_queue.py、publish.py |
| 晨報排程、共用背景程式 | daily.py、worker.py |
| 版本查詢與下載 | updates.py |

跑者資料位於Mac使用者的 `Library/Application Support/MarathonCoach`。程序間以操作鎖協調，儲存採原子替換與三份循環備份。外部寫入失去回應時先查證，不能藉由回復舊檔忽略待核對的寫入。

## 發行邊界

`manifest.json` 管理版本和來源，`server/runtime-files.json` 列出執行檔與授權聲明。`scripts/package.py` 依清單建立ZIP。安裝入口來自 `scripts/desktop.cjs`，Claude註冊由 `scripts/install.cjs` 處理。開發用AGENTS.md留在原始碼，ZIP根目錄的同名檔只取自 `scripts/INSTALL.md`。更新程式支援舊版格式，正式發布只有一份ZIP。
