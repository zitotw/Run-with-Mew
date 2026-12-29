# Coach Mew 專案指引

處理安裝、更新或移除時只需讀 [scripts/INSTALL.md](scripts/INSTALL.md)。原始碼可用 `python3 scripts/package.py` 產生ZIP。跑步諮詢以MCP啟動指引為準。

## 開發

- 先讀 [通用開發規範](docs/CODING.md) 和 [產品決策](docs/PRODUCT.md)。依任務讀 [架構](docs/ARCHITECTURE.md)、[資料保護](SECURITY.md) 或 [驗收方式](docs/TESTING.md)。
- 此目錄才是公開專案根目錄。若外層另有Git工作區，只從乾淨的公開專案副本提交。排除私人訓練資料、歷史安裝包和外層指引。
- 依 [.agents/skills/mew-development/SKILL.md](.agents/skills/mew-development/SKILL.md) 選擇修改與驗證流程。在已安裝開發依賴的環境執行 `python3 scripts/check.py`。
- 使用測試帳號替身與暫存HOME。不要啟用真實排程、登入Garmin或修改使用者的桌面設定。
- 調整對話行為時維護 `server/prompts.json`、MCP工具說明及情境測試。安裝包只攜帶安裝指引與執行時所需檔案。

## 發布

- 每版依[固定驗收要求](docs/REQUIREMENTS.md)選擇驗收範圍，依[量測標準](docs/BENCHMARKS.md)比較前版。逐版複查[R15舊程式與檔案清理](docs/REQUIREMENTS.md#如何判斷舊程式能否移除)，保留升級及復原仍需要的程式。查看[發布程序](docs/RELEASING.md)、[版本紀錄](CHANGELOG.md) 和 [.agents/skills/mew-release/SKILL.md](.agents/skills/mew-release/SKILL.md)。
- 僅在要求發布時觸發正式流程。驗證指定提交、全部必要檢查與同一份ZIP的SHA-256。沒有對應記錄就標示待驗證。
