# Coach Mew / 喵喵教練

[English](#english) · [繁體中文](#繁體中文)

## English

Coach Mew is a running coach for Codex in ChatGPT, Claude Desktop and Gemini in Antigravity. It can build a training plan based on your Garmin running history.

The source code is publicly available. You’re welcome to modify and share it for noncommercial use under the licence. Coach Mew is in public beta, and we’d love your feedback.

Whether you’re planning next week’s runs or training for a race, you can talk to Coach Mew about which sessions went well, why you couldn’t finish a workout and what to adjust next. If you follow a particular training method, share a reference such as an ebook and ask Coach Mew to build your plan around it.

### Installation

If your AI assistant can install software on your Mac, send it this message.

> Please install Coach Mew for me from https://github.com/zitotw/Run-with-Mew

[Download Coach Mew from GitHub](https://github.com/zitotw/Run-with-Mew/releases)

You’ll need Node.js 18 or later and Python 3.12–3.14.

| App | Install or upgrade | Uninstall |
| --- | --- | --- |
| Codex in ChatGPT | `node install.cjs codex` | `node install.cjs uninstall codex` |
| Claude Desktop | `node install.cjs claude` | `node install.cjs uninstall claude` |
| Gemini in Antigravity | `node install.cjs antigravity` | `node install.cjs uninstall antigravity` |

### Getting started

Coach Mew asks about your current training and any races you’re preparing for. You don’t need a race goal to get started. If you connect your Garmin account, Coach Mew imports summaries of your runs from the past year and uses them to plan your training.

You can use Coach Mew’s default approach, choose a specific training method or share a PDF or EPUB as a reference.

### Morning briefings

Morning briefings are on by default once you finish setup. Coach Mew starts preparing your briefing at 4:00 a.m. local time each day. You can set a different time in each app. On Mondays, your briefing compares last week’s plan with what you actually ran, then shows this week’s schedule.

### Race weather

Coach Mew checks the forecast for your race location and lets you know what weather to expect as race day approaches.

### Settings

If you use several AI apps on the same Mac, choose one as your primary app. For example, say “Make Codex my primary app.” Use your primary app to discuss your runs, give feedback on workouts, manage your Garmin connection and plan your training.

The other apps handle notifications. In each one, you can read saved briefing summaries, turn briefings on or off, set the briefing time or choose a different primary app.

Say “Settings” in your primary app to see **Training**, **Garmin**, **Briefing**, **Race weather**, **Primary app** and **More**. Under **More**, you can manage local data, check for software updates and open **Feedback and reports**.

### Feedback and reports

Say “Help me report a problem” and Coach Mew will draft a short summary for you to review. You can also open the [Google Form](https://docs.google.com/forms/d/e/1FAIpQLSeP8yAGAmZRwgJZutWQJpXbOKaVwF4Vv58JYqlc0jgqbsStDw/viewform?usp=dialog) directly.

For a public discussion, open a [GitHub Issue](https://github.com/zitotw/Run-with-Mew/issues/new). Your GitHub username and everything you post will be public. Leave out contact details, personal training plans, health information, login details and sensitive security information.

### Updates, data and removal

Coach Mew checks for updates on the first day of each month and waits for your approval before installing them. If an older version can’t safely use your data, update Coach Mew and restart the affected app before continuing.

To uninstall Coach Mew, tell your AI assistant “Check how Coach Mew was installed, then remove it and keep my running records.”

You can also remove older versions manually.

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

喵喵教練是一個開源的跑步教練，適用於ChatGPT Codex、Claude Desktop和Antigravity Gemini，可以連接你的Garmin跑步資料，為你安排課表。
原始碼公開，歡迎大家依授權條款修改、分享，供非商業使用。目前在beta-testing公開測試階段，歡迎大家多多意見回饋。

喵喵教練可以幫你安排每週課表或準備比賽。你可以跟他討論哪些課跑得順、哪一堂沒跑完、原因是什麼，以及接下來怎麼調整。
如果你有偏好的訓練方法，也可以把相關資料（例如電子書）交給喵喵教練，請他依照這套方法安排課表。

### 安裝

如果你的AI能操作電腦，把Run-with-Mew專案網址交給它，說「https://github.com/zitotw/Run-with-Mew，幫我安裝喵喵教練」

[喵喵教練GitHub版本下載頁](https://github.com/zitotw/Run-with-Mew/releases)

需要Node.js 18以上及Python 3.12–3.14。

| 平台 | 安裝或升級 | 移除 |
| --- | --- | --- |
| ChatGPT內的Codex | `node install.cjs codex` | `node install.cjs uninstall codex` |
| Claude Desktop | `node install.cjs claude` | `node install.cjs uninstall claude` |
| Antigravity內的Gemini | `node install.cjs antigravity` | `node install.cjs uninstall antigravity` |

### 初次使用

第一次使用時，喵喵教練會確認你目前的跑步規劃和目標賽事。沒有目標賽事也可以使用。
連接你的Garmin帳號後，喵喵教練會匯入最近一年的跑步摘要，並幫你規劃課表。
除了預設的AI核心，你也可以選擇特定的訓練系統，或提供特定的PDF、EPUB給他參考。

### 晨報

完成初次設定後，晨報預設開啟，每天當地時間清晨4點開始準備，也可以在各平台分別調整時間。週一晨報會對照上週課表與實跑紀錄，再列出本週安排。

## 比賽天氣

喵喵教練會依照目標賽事的地點，幫你查詢天氣預報，並在比賽即將到來時提醒你。

### 設定

在同一台Mac上使用多個AI平台時，請指定一個主要平台，例如「把Codex設為主要平台」。所有跑步相關的對話、回饋、Garmin操作和排課都在這裡進行。其餘平台會是通知平台，可以看已準備好的晨報摘要、調整自己的晨報開關和時間、切換主要平台。

在主要平台說「設定」，就能看到「我的訓練」、「Garmin」、「晨報」、「賽事天氣」、「使用平台」和「更多設定」。在「更多設定」裡可以管理本機資料、檢查軟體更新和開啟「意見與問題回報」。

### 意見與問題回報

跟喵喵教練說「幫我回報問題」，喵喵教練會整理一段摘要給你確認。也可以直接開啟[Google表單](https://docs.google.com/forms/d/e/1FAIpQLSeP8yAGAmZRwgJZutWQJpXbOKaVwF4Vv58JYqlc0jgqbsStDw/viewform?usp=dialog)。

想公開討論也可以建立[GitHub Issue](https://github.com/zitotw/Run-with-Mew/issues/new)。你的GitHub帳號和內容都會公開。請勿附上聯絡方式、個人課表、健康資料、登入資訊或敏感的資安細節。

### 更新、資料與移除

喵喵教練每月1日檢查新版，等你同意才安裝。如果舊版無法安全使用資料，請先更新並重開受影響的平台再繼續。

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

