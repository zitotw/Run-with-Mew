# 第三方工具與致謝

- **Garmin Connect 整合**採用 [python-garminconnect](https://github.com/cyberjunky/python-garminconnect)，套件名稱 garminconnect，版本 0.3.16，MIT 授權。感謝 Ron Klinkien（@cyberjunky）與上游貢獻者維護非官方 Garmin 整合。此專案與 Garmin 並無隸屬關係。
- 初次使用真實 Garmin 連線時，pip 依 server/garmin.lock 下載 Python 套件。各套件保有上游授權，其發布檔及授權聲明一同安裝。安裝包本身附上版本清單及本專案的介接程式。自 v0.9.2 起，Garmin 整合使用限制目的地的 Requests 連線，包括登入、雙重驗證及重新導向。SDK 的依賴清單包含 curl_cffi，但教練停用了這條傳輸路徑。
- 對話擴充依循 [Model Context Protocol](https://modelcontextprotocol.io/) 與 [MCP Bundle](https://github.com/modelcontextprotocol/mcpb) 規格；使用 [Node.js](https://nodejs.org/) 及 macOS 隨附的 [SQLite](https://sqlite.org/)。

- FIT 解碼使用 fitdecode 0.11.0（Jean-Charles Lefebvre，MIT）。隨附的 fitdecode-0.11.0.zip 包含原始授權文字。
