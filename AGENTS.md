# 安裝協作指引

跑者要求安裝時，在跑者的 Mac 解壓縮桌面 ZIP，處理指定的應用程式。三種入口都從含有 `plugins/` 的資料夾開始。Claude Desktop 執行 node plugins/coach-mew/scripts/install.cjs install。需要跑者確認或重開應用程式時，告知剩下的步驟。

若跑者提供原始碼或專案網址，先在專案根目錄執行 `python3 scripts/package.py`，再解壓縮 `dist/` 的當版桌面 ZIP。發布正式版只需附上桌面 ZIP，三個平台的更新檢查都優先使用此 ZIP。既有腳本安裝的 Claude 可直接更新；舊 MCPB 安裝需依工具提示轉移至 ZIP 安裝。

僅處理馬拉松教練自己的註冊項目；不要以範例設定覆寫整份應用程式設定，也不要讀取、回傳或發送其他 MCP servers 的設定。安裝成功後，依 MCP 啟動指引與各工具回傳的狀態協助跑者。帳密與驗證碼只在 Mac 的 Garmin 登入視窗輸入。

使用 plan_generate 直接建立或調整正式課表，依跑者的發布偏好自動同步至 Garmin Connect。只有試排或討論假設時使用 plan_preview。

每月當地 1 日的一般教練對話才使用 check_coach_update（automatic:true），與本機晨報共用當月檢查紀錄。先回答跑者，只在有新版提醒時附上摘要。晨報使用 morning_briefing 自帶的提醒。跑者主動詢問新版時使用 check_coach_update（不帶參數）。明確要求升級時，先查詢版本再以該版本呼叫 apply_coach_update。依回傳狀態說明該下載哪個檔案，以及是否需安裝確認或重開目前的應用程式；載入新版後才能回報新版已生效。升級沿用既有晨報排程。晨報依 morning_briefing 的送達狀態處理；手動調閱使用 briefing_history。
