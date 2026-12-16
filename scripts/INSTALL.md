# Coach Mew 安裝協作指引

使用跑者的對話語言。只安裝、升級或移除指定的平台。從GitHub正式版取得唯一的 `coach-mew-desktop-vX.Y.Z.zip`，以GitHub資產的SHA-256核對下載檔，再解壓縮。未能核對時說明缺口。從解壓後含有 `install.cjs` 的根目錄執行指令。

1. 用 `node install.cjs doctor` 檢查Mac、Node.js、Python和套件。
2. 以 `codex`、`claude` 或 `antigravity` 代換下列的HOST。舊MCPB安裝先從Claude Extensions移除，保留跑者資料。
3. 安裝或升級用 `node install.cjs HOST`。移除用 `node install.cjs uninstall HOST`。
4. 執行 `node install.cjs doctor HOST` 確認註冊狀態與版本。請跑者重開對應程式，從新對話確認外掛已載入。只有確認載入後才能回報新版已生效。

只處理Coach Mew自己的註冊。保留其他外掛、跑步紀錄和既有晨報偏好。不要讀出、顯示或傳送其他MCP服務的設定。Garmin帳密與驗證碼只在Mac登入視窗中輸入。

只有跑者明確要求實機測試才執行 `node install.cjs watch-test`。在確認視窗核對空白日期，只建立一堂五分鐘的Coach Mew Test。由跑者確認手錶收件。只在要求取消測試排程時執行 `node install.cjs cancel-watch-test`。

完成後依MCP啟動指引和各工具回傳的狀態協助跑者。
