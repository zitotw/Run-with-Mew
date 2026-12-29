# Coach Mew 安裝協作指引

使用跑者的對話語言。只安裝、升級或移除指定的平台。從GitHub正式版取得唯一的 `coach-mew-desktop-vX.Y.Z.zip`，以GitHub資產的SHA-256核對下載檔，再解壓縮。未能核對時說明缺口。從解壓後含有 `install.cjs` 的根目錄執行指令。

1. 用 `node install.cjs doctor` 檢查Mac、Node.js、Python和套件。
2. 以 `codex`、`claude` 或 `antigravity` 代換下列的HOST。舊MCPB安裝先從Claude Extensions移除，保留跑者資料。
3. 安裝或升級用 `node install.cjs HOST`。移除用 `node install.cjs uninstall HOST`。
4. 執行 `node install.cjs doctor HOST` 確認註冊狀態與版本。請跑者重開對應程式，從新對話確認外掛已載入。只有確認載入後才能回報新版已生效。

只處理Coach Mew自己的註冊。保留其他外掛、跑步紀錄和既有晨報偏好。不要讀出、顯示或傳送其他MCP服務的設定。Garmin帳密與驗證碼只在Mac登入視窗中輸入。

完成後依MCP啟動指引和各工具回傳的狀態協助跑者。

## 跨平台更新

升級前提醒跑者先關閉從其他資料夾手動啟動的舊版。未登記的舊程序可能不在版本清單內。

使用 `coach_status` 查詢 `versions` 比對最近載入版本和安裝紀錄，另用 `node install.cjs doctor` 核對註冊。未確認的入口先保留。一般更新可延後或略過。遇到required_updates，先說明要更新、完全退出後重開或核對的平台。也可經跑者同意解除安裝不再使用的整合。課表和訓練資料保留。分工暫停時不可改課、同步或從舊版還原。收到明確要求後，使用 `apply_coach_update` 傳入目標版號和選定的hosts。也可以在已核對的ZIP根目錄執行 `node install.cjs install codex claude antigravity`，只列出獲准的平台。

舊版更新程式若找不到ZIP、連線逾時或占用同步鎖，待原程序結束後用已核對的ZIP安裝。首次安裝可沒有資料，重新安裝要保留既有資料。遇到中斷先看升級紀錄和現有版本，確認資料未變更才接續。已回復的失敗版本不可自動重裝。資料有衝突時保留兩份副本，避免用日常備份覆蓋。更新及驗證期間不得操作Garmin課程。透過教練升級時，已核對的ZIP會保留到選定的平台都確認啟動。經跑者同意重試時，重新核對GitHub正式版本和檔案雜湊，只處理尚未完成的平台。
