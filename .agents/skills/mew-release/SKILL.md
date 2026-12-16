---
name: mew-release
description: 準備或驗證Coach Mew版本、GitHub Actions、桌面ZIP和GitHub Release時使用。區分本機打包、演練和已授權的正式發布。
---

# 版本驗收

1. 讀取docs/RELEASING.md與CHANGELOG.md。確認來源是獨立的公開專案，核對工作樹、版本遞增及實際差異。
2. 用開發環境執行 `python3 scripts/check.py`。保留版本、檔名、測試結果和SHA-256。區分隔離環境、真實聊天與手錶收件。
3. 只有準備或檢查要求時在本機完成。已有遠端演練授權時，從main手動啟動驗證，關閉publish。
4. 具備正式發布要求時確認目標提交，從main啟動同一工作流程，填入完整版本標籤並勾選publish。檢查必要工作、正式資產與下載雜湊。
5. 中斷時先查工作紀錄、草稿和標籤。保留既有版本。不可盲目重試、刪除標籤或另傳一份本機ZIP。
6. 回報實際狀態、提交、工作流程連結、已核對的資產與未完成驗證。
