# Coach Mew / 喵喵教練

[English](#english) · [繁體中文](#繁體中文)

## English
Garmin Coach often suggests unrealistic training plans, while most other running coach apps charge a monthly subscription fee. Coach Mew is an AI extension for Mac that works with Codex in ChatGPT, Claude Desktop and Gemini in Antigravity. Its source code is public. You’re welcome to modify and share it for noncommercial use under the licence.

Coach Mew builds a plan for your race, reviews your runs day by day, and adjusts upcoming plans as you go. If you follow a particular training method, you can give Coach Mew a reference, such as a keyword, a link, or an ebook, and ask it to plan your training around that method.

### Installation

If your AI assistant can operate your Mac, send it this request with the project URL.

> Please install Coach Mew for me using https://github.com/zitotw/Run-with-Mew

[Coach Mew releases on GitHub](https://github.com/zitotw/Run-with-Mew/releases)

Requires Node.js 18 or later and Python 3.12–3.14. Download the desktop ZIP and extract it. From the extracted folder, run `node install.cjs doctor` to check your Mac, then choose one app.

| App | Install or upgrade | Uninstall |
| --- | --- | --- |
| Codex in ChatGPT | `node install.cjs codex` | `node install.cjs uninstall codex` |
| Claude Desktop | `node install.cjs claude` | `node install.cjs uninstall claude` |
| Gemini in Antigravity | `node install.cjs antigravity` | `node install.cjs uninstall antigravity` |

Restart the app. Ask Coach Mew to check your setup. Diagnostics run offline and do not verify Garmin or watch delivery.

### Getting started

Coach Mew will ask you to connect your Garmin Connect account so it can download your runs from the past year. It will also ask which race you’re training for and how your training is going.

You can use Coach Mew’s default coaching approach, choose a particular training method, or provide specific references.

### Your training plan

Morning briefings are enabled by default during setup. Coach Mew prepares your plan each morning at 4:00 a.m. local time and includes the week’s schedule on Mondays. With Garmin connected, Coach Mew automatically schedules each workout in Garmin Connect as soon as it generates your plan. Your watch receives the workouts the next time it syncs.

Ask for today's advice to refresh a briefing after a late watch sync. You can also review 8 weeks, 12 weeks or 365 days of training. Interval analysis uses labelled FIT laps or laps aligned to a matched workout. Codex and Antigravity store briefings locally. Claude chat delivery requires a confirmed Cowork schedule.

### Updates, local data and removal

On the first of each month, Coach Mew checks for updates once when it runs on your Mac. You can also ask it to check at any time. You decide whether to install an update.

Your training plan and briefings are stored in `~/Library/Application Support/MarathonCoach/personal/`. The adjacent `garmin/`, `demo/` and `runtime/` folders contain Garmin components, sample data and the program installed by the script, respectively. Say “Disconnect Garmin” to remove the login credentials saved on your Mac.

Coach Mew keeps up to three previous local saves. Ask it to list available backups if your plan is missing or damaged. Restoring requires your approval and pauses automatic publishing until you review the Garmin calendar.

To remove Coach Mew, tell your AI assistant “Check how Coach Mew was installed, then remove it and keep my running records.”

The installer keeps your running records. For older installations, you can also remove it manually.

| Installation | How to remove it |
| --- | --- |
| Codex | Remove Coach Mew in the plugin manager. |
| Antigravity | Remove `~/.gemini/config/plugins/coach-mew/` and restart Antigravity. |
| Claude Desktop | From the extracted folder, run `node plugins/coach-mew/scripts/install.cjs uninstall` and restart Claude Desktop. This keeps your running records. |

### Licence and credits

You can use Coach Mew for your own training, modify the code, and share it for noncommercial purposes. Selling a modified version, including it in a paid subscription, or using it to provide paid coaching requires separate permission.

When sharing Coach Mew, include the licence, describe your changes, and link to the [original project](https://github.com/zitotw/Run-with-Mew). Credit the original work as **Coach Mew / Run-with-Mew by Zito Tseng (@zitotw) and the project contributors**.

Anyone who receives your version must be able to get its editable source code, coaching prompts and packaging scripts free of charge, and to modify and share them under the same terms. If you offer your version through a website, runners who use it have the same rights. Changes you make for your own use can stay on your computer.

Coach Mew uses [python-garminconnect](https://github.com/cyberjunky/python-garminconnect) to connect to Garmin Connect, read running activities and sync workouts. Thanks to Ron Klinkien (@cyberjunky) and all the contributors who develop and maintain this MIT-licensed library.

[Full licence](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md)

## 繁體中文

Garmin Coach的課表常常不切實際，市面上的教練軟體則是幾乎都要月費訂閱。
喵喵教練是一個開源的替代方案，作為Mac的AI擴充套件，適用於ChatGPT Codex、Claude Desktop和Antigravity Gemini。
原始碼公開，歡迎大家依授權條款修改、分享，供非商業使用。
喵喵教練可以幫你針對賽事安排課表，評估每天每週的跑步紀錄，並且及時修正規劃。
如果你有偏好的訓練方法，也可以把相關資料（例如電子書）交給喵喵教練，請他依照這套方法安排課表。

### 安裝

如果你的AI能操作電腦，把Run-with-Mew專案網址交給它，說「https://github.com/zitotw/Run-with-Mew，幫我安裝喵喵教練」

[喵喵教練GitHub版本下載頁](https://github.com/zitotw/Run-with-Mew/releases)

需要Node.js 18以上及Python 3.12–3.14。下載桌面版ZIP並解壓縮後，可在資料夾內執行 `node install.cjs doctor` 檢查環境，再選擇要使用的AI。

| 平台 | 安裝或升級 | 移除 |
| --- | --- | --- |
| ChatGPT內的Codex | `node install.cjs codex` | `node install.cjs uninstall codex` |
| Claude Desktop | `node install.cjs claude` | `node install.cjs uninstall claude` |
| Antigravity內的Gemini | `node install.cjs antigravity` | `node install.cjs uninstall antigravity` |

重開應用程式後，可以請喵喵教練檢查設定進度。環境診斷會在本機執行，Garmin連線和手錶收件需另外確認。

### 初次使用

喵喵教練會請你連線至你的Garmin Connect帳號，以下載你過去一年的跑步紀錄。喵喵教練也會詢問你的目標賽事是哪一場，及當下的訓練狀態。
除了預設的AI核心，你也可以選擇特定的訓練系統，或提供特定的PDF、EPUB給他參考。

### 課表

初次設定會預設開啟晨報。喵喵教練預設每天當地時間清晨4點整理當天的跑步規劃，週一也會整理當週課表。連上Garmin後，喵喵教練一產生正式課表，就會自動把訓練排進Garmin Connect。手錶下次同步時就會收到。

如果手錶在晨報產生後才同步，直接問「今天怎麼跑？」就會重新查詢。也可以回顧近8週、12週或365天的跑量。間歇分析會使用有標記的FIT分圈，或與已配對課表吻合的分圈。Codex和Antigravity的晨報可在對話中調閱。Claude要在聊天視窗收到晨報，需要確認Cowork排程。

### 更新、資料與移除

每月1日，喵喵教練在Mac上執行時會自動檢查一次新版。你也可以隨時請教練檢查，由你決定是否安裝。

個人課表與晨報存在`~/Library/Application Support/MarathonCoach/personal/`。同一層的`garmin/`、`demo/`和`runtime/`分別存放Garmin元件、範例資料和腳本安裝的程式。說「中斷Garmin連線」可以移除本機登入憑證。


喵喵教練會保留最近三次存檔前的本機備份。檔案遺失或損毀時，可請教練列出能復原的備份。復原需要你同意，並會暫停自動發布，方便你先核對Garmin行事曆。

如果你想移除喵喵教練，可以跟AI說「幫我確認安裝方式，移除喵喵教練，保留我的跑步紀錄。」
舊版也能依照下表手動移除。

| 安裝方式 | 如何移除 |
| --- | --- |
| Codex | 在外掛管理介面移除喵喵教練。 |
| Antigravity | 移除`~/.gemini/config/plugins/coach-mew/`，再重開Antigravity。 |
| Claude Desktop| 在資料夾執行`node plugins/coach-mew/scripts/install.cjs uninstall`，再重開Claude Desktop。跑步紀錄會保留。 |


### 授權與出處

你可以用喵喵教練訓練、修改程式，並以非商業用途分享。
販售改版、包進付費訂閱，或用它提供收費教練服務，都需要另行取得授權。

分享時請附上授權條款，說明自己改了哪些部分，並註明「**原作：喵喵教練Coach Mew / Run-with-Mew，Zito Tseng @zitotw與專案貢獻者**」，附上[原始專案網址](https://github.com/zitotw/Run-with-Mew)。收到改版的人必須能免費取得該版本可編輯的程式碼、教練提示詞與打包腳本，並依相同條款繼續修改和分享。若以網站提供改版教練，使用它的跑者也有相同權利。只供自己使用的修改可以保留在本機。

喵喵教練透過[python-garminconnect](https://github.com/cyberjunky/python-garminconnect)連接Garmin Connect，讀取跑步紀錄並同步課表。感謝Ron Klinkien（@cyberjunky）與所有貢獻者開發、維護這個採用MIT授權的開源套件。

[完整授權條款](LICENSE) · [第三方授權](THIRD_PARTY_NOTICES.md)

