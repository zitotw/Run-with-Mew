# 安裝協作指引

只安裝跑者指定的平台。優先下載GitHub正式版的coach-mew-desktop-vX.Y.Z.zip，核對GitHub提供的SHA-256再解壓縮。若只有原始碼，先在專案根目錄執行 python3 scripts/package.py，再解壓縮dist內的桌面ZIP。正式發行只附上這一個ZIP。

從解壓縮後含有install.cjs的根目錄執行 node install.cjs doctor，檢查Node.js、Python和主程式。將下方HOST換成codex、claude或antigravity。安裝或升級執行 node install.cjs HOST，移除執行 node install.cjs uninstall HOST。完成後執行 node install.cjs doctor HOST，再請跑者重開對應程式。註冊成功和聊天中已載入外掛是不同狀態。舊MCPB安裝請先從Claude Extensions移除，保留個人資料。

只有跑者明確要求測試手錶時，才可執行 node install.cjs watch-test。確認視窗會顯示空白日期。確認後只建立一堂五分鐘的Coach Mew Test。由跑者確認手錶收件。要求取消測試排程時才執行 node install.cjs cancel-watch-test。

僅處理馬拉松教練自己的註冊項目；不要以範例設定覆寫整份應用程式設定，也不要讀取、回傳或發送其他 MCP servers 的設定。安裝成功後，依 MCP 啟動指引與各工具回傳的狀態協助跑者。帳密與驗證碼只在 Mac 的 Garmin 登入視窗輸入。

使用 plan_generate 直接建立或調整正式課表，依跑者的發布偏好自動同步至 Garmin Connect。只有試排或討論假設時使用 plan_preview。

每月當地 1 日的一般教練對話才使用 check_coach_update（automatic:true），與本機晨報共用當月檢查紀錄。其他日期可從setup_status或runner_week讀取尚未送達的pending_release，不額外連網。先回答跑者，只在有新版提醒時附上摘要。只有收到送達收據或跑者明確回覆時才呼叫confirm_update_notice。晨報使用 morning_briefing 自帶的提醒。跑者主動詢問新版時使用 check_coach_update（不帶參數）。明確要求升級時，先查詢版本再以該版本呼叫 apply_coach_update。依回傳狀態說明該下載哪個檔案，以及是否需安裝確認或重開目前的應用程式；載入新版後才能回報新版已生效。升級沿用既有晨報排程。晨報依 morning_briefing 的送達狀態處理；手動調閱使用 briefing_history。
