# Coach Mew / 喵喵教練

[English](#english) · [繁體中文](#繁體中文)

## English
Garmin Coach often suggests unrealistic training plans, while most other running coach apps charge a monthly subscription fee. Coach Mew is an AI extension for Mac that works with Codex in ChatGPT, Claude Desktop and Gemini in Antigravity. Its source code is public. You’re welcome to modify and share it for noncommercial use under the licence.

Coach Mew helps you plan a week of running or prepare for a race. You can discuss what went well, why a workout fell short and what to change next. If you follow a particular training method, give Coach Mew a keyword, a link or an ebook to use as a reference.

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

If you use multiple apps, first choose your [primary app](#settings). To get a weekly plan, start with something like “I can run on Tuesdays, Thursdays and Sundays.” You can start without a race or a Garmin account. If you connect Garmin, Coach Mew imports running summaries for the past 365 days, including today.

You can use Coach Mew’s default coaching approach, choose a particular training method, or provide specific references.

### Your training plan

Morning briefings are on by default once setup is complete. Coach Mew prepares your briefing at 4:00 a.m. local time unless you choose another time in that app. Monday’s briefing compares last week’s plan with your actual runs and shows this week’s schedule.

Ask “Would moving Thursday’s run to Friday leave me too tired?” for advice. You can also try a schedule without changing your plan or Garmin calendar. Say “Save this draft” to keep it for later. “Move Thursday’s run to Friday” changes your plan directly. With Garmin connected and automatic scheduling on, Coach Mew sends new workouts and changes to Garmin Connect unless you ask to keep them on your Mac. Your watch can receive scheduled workouts on its next sync. Scheduling alone doesn’t confirm delivery to the watch.

If you ask to sync Garmin, Coach Mew reports what changed. Turning off briefings keeps the daily sync running while your Mac is awake and connected. Ask your primary app for today's advice after a late watch upload, or ask for a review of the last 8 weeks, 12 weeks or 365 days. You can find past runs by date, distance, matched workout type, recorded effort or average heart rate.

Interval analysis uses labelled FIT laps or laps aligned to a matched workout. See [Settings](#settings) for delivery options in each app.

Ask to see your briefing for today's summary, or specify up to 31 days for daily summaries. Ask the primary app for a full briefing to see saved details. These may be the facts used to write the briefing, so the exact chat wording may be unavailable. Training reviews use recorded activities.

Your Mac prepares the briefing. If you reschedule or cancel a run later, today’s summary shows the change and the current plan. The original briefing stays in your history. Only the primary app saves a training recommendation. If it hasn’t reviewed today’s data or the evidence has changed, the other apps mark the suggestion as pending. Ask “How should I run today?” in the primary app. Saving advice leaves the plan and Garmin calendar unchanged.

Ask why a workout falls on a particular day or how it fits the weekly goal. Coach Mew keeps the original purpose and later changes when they are recorded. Older plans may have gaps.

### Race conditions

Add the race venue, local start time, time zone and expected finish duration. Coach Mew can compare historical conditions with weekly outlooks and forecasts for your race hours. It shares results across your Mac apps. Local coverage varies by country and may require your AI assistant to check the official forecast. A sleeping Mac cannot guarantee timely alerts.

Race weather lookups send the race area and time to [Open-Meteo](https://open-meteo.com/) or supported local services. Starting with v0.9.23, weather lookups use only the race venue. Earlier versions with outdoor run comparisons, including v0.9.22, may also store an approximate starting location and send the approximate location and time for activity weather lookups.

### Settings

If you use multiple apps on one Mac, choose a primary app for all coaching. Say “Make Codex my primary app.” Other apps can show saved briefing summaries, change their own briefing time or switch, and let you choose a different primary app. They can also help you report a problem or suggest an improvement. For other training requests, they direct you to the primary app. Coach Mew doesn’t save your message as feedback or forward it.

To switch, say “Make Claude my primary app.” Switching keeps your plan, Garmin calendar and briefing preferences intact. Repeat your request in the new primary app. If the tool list hasn’t refreshed, start a new chat or reopen the app.

Under Briefing, you see only the switch and time for the app you’re using. Say “Set my briefing to 6:30 a.m.” to change it here. Open the app you want to change. Each app keeps its own time and starts with your previous setting on upgrade. All apps share the daily Garmin sync. Claude chat delivery still needs a confirmed Cowork schedule. In Codex and Antigravity, ask to see your saved briefing.

In your primary app, say “Settings” to see Training, Garmin, Briefing, Race weather, Primary app and More. Under More you can manage local data, check for software updates and open Feedback and reports. Changing the conversation language can also change future briefings. Quoting a title in another language keeps your preference.

Workouts created before connecting Garmin stay on your Mac. For a long plan, Coach Mew reports how many workouts Garmin Connect has confirmed and how many remain. If a request is interrupted, ask “Where did we get to with my season plan?”

You can create a manual backup, restore one after reviewing the impact, or export a selected category. Clearing active training leaves separate copies, settings and Garmin records in place. Activities may return on the next sync. Older recovery copies may still contain location information.

Local diagnostic records contain only the Coach Mew version, platform and a fixed code. Ask to see or clear them. You can turn off recording or invitations to share. Nothing is automatically sent to the developer.

### Feedback and reports

In any app, say “I have a suggestion for the developer” or “Help me report a problem.” Coach Mew drafts a short summary for you to review. You can also open the [Google Form](https://docs.google.com/forms/d/e/1FAIpQLSeP8yAGAmZRwgJZutWQJpXbOKaVwF4Vv58JYqlc0jgqbsStDw/viewform?usp=dialog) directly. All six fields are optional.

With your approval, a link can prefill the summary, app version and AI platform. Coach Mew fills in “diagnosis code” only if a code matches this issue. Prefilled values can remain in browser history. Enter your name or email only in the form if you want to. Review and submit it yourself.

Prefer a public discussion? Open a [GitHub Issue](https://github.com/zitotw/Run-with-Mew/issues/new). Your GitHub account and issue will be public. Leave out contact details, workouts, health information, credentials and security-sensitive details.

### Updates, local data and removal

Coach Mew checks on the first of the month or the next time it runs. A failed lookup can retry up to three times that month. You can check manually, choose which apps to update, or defer or skip an optional update. Installation requires your approval. If a version cannot safely use your data, update and restart the affected app before continuing.

All apps sharing a plan need Coach Mew v0.9.23 or later and compatible permissions and data formats. If one app still runs an older copy, coaching, sync and briefings pause. Ask for “platform versions” to see which app to update or restart. You can remove an unused integration and keep your plan and training history. If an old app reports a damaged file, close it and check the current version before attempting a restore. Compatible version differences only trigger a reminder.

Before upgrading, close any old copy you started manually from another folder. It may not appear in the version list. The installer keeps a separate recovery copy before upgrading. Restart each selected app and open a new chat to confirm the loaded version. If verification fails, Coach Mew checks for changes before attempting recovery. If another app has changed your data, keep both copies until the conflict is resolved.

Your training plan and briefings are stored in `~/Library/Application Support/MarathonCoach/personal/`. The adjacent `garmin/` and `runtime/` folders hold Garmin components and the program installed by the script. Older installations may also have sample data in `demo/`. Say “Disconnect Garmin” to remove the login credentials saved on your Mac.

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

