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

Garmin Coach的課表常常不切實際，市面上的教練軟體則是幾乎都要月費訂閱。
喵喵教練是一個開源的替代方案，作為Mac的AI擴充套件，適用於ChatGPT Codex、Claude Desktop和Antigravity Gemini。
原始碼公開，歡迎大家依授權條款修改、分享，供非商業使用。
喵喵教練可以幫你安排每週課表或準備比賽。你可以跟他討論哪些課跑得順、哪一堂沒跑完、原因是什麼，以及接下來怎麼調整。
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

如果使用多個平台，先選擇[主要平台](#設定)。想排一週的課表，可以直接說「我每週二、四、日有空跑」。沒有目標賽事、沒連Garmin也能開始。選擇連接Garmin後，教練會匯入含今天在內近365天的跑步摘要。
除了預設的AI核心，你也可以選擇特定的訓練系統，或提供特定的PDF、EPUB給他參考。

### 課表

完成初次設定後，晨報預設開啟，每天當地時間清晨4點開始準備，也可以在各平台分別調整時間。週一晨報會對照上週課表與實跑紀錄，再列出本週安排。

問「週四改到週五會不會太累？」教練會分析前後幾天的安排。你也可以請教練試排，正式課表和Garmin行事曆都會保留。想留著之後再看，就說「先幫我存這份草稿」。說「把週四的跑步改到週五」就會直接改課。連上Garmin且開啟自動同步課表時，教練會將正式排定或修改的課程送到Garmin Connect，除非你指定只改本機。手錶下次同步時可以收到課表，光看行事曆還無法確認手錶是否收到。

說「幫我同步Garmin」，教練只會回報同步結果。關閉晨報後，只要Mac保持喚醒、連網且已連接Garmin，每天仍會同步。手錶較晚上傳時，可在主要平台問「今天怎麼跑？」。你也可以回顧近8週、12週或365天的跑量，或依日期、距離、已配對的課程類型、費力程度或平均心率找出過去的跑步紀錄。

間歇分析會使用有標記的FIT分圈，或與已配對課表吻合的分圈。各平台的晨報接收方式見[設定](#設定)。

Mac負責準備晨報。之後若改期或取消，今天的通知摘要會標出變更，顯示最新安排。原始晨報仍可回顧。主要平台負責判讀並保存今日建議和簡短理由。若尚未判讀或資料已變動，通知平台只呈現已保存的晨報內容，標明建議待評估。請在主要平台問「今天怎麼跑？」。儲存建議不會改動正式課表或Garmin行事曆。

說「看晨報」會看到今天的摘要。也可以說「整理最近七天的晨報」，一次最多查31天。想看細節時，請在主要平台指定「完整晨報」。如果當時只保存產生晨報的資料，就無法逐字還原聊天內容。回顧訓練表現時，教練會優先查實際活動紀錄。

你可以問「這堂課為什麼排在週四？」或「這週最重要的是哪一堂？」喵喵教練會保留已記錄的訓練目的和歷次調整原因。舊課表可能缺少這些資訊。

### 比賽天氣

提供比賽地點、當地起跑時間、時區和預計完賽時間後，喵喵教練能比較歷史同期氣候、每週趨勢和比賽時段的預報。幾個平台會共用查詢結果。各地提供的資料不同，有時需要請AI查閱當地官方預報。Mac休眠時無法保證即時提醒。

查詢賽事天氣時，教練會把賽區和時段傳給[Open-Meteo](https://open-meteo.com/)或支援的當地氣象服務。從v0.9.23起，天氣查詢只使用賽事地點。具備戶外跑步天氣比較功能的舊版（包括v0.9.22）也可能保留跑步起點的概略位置，並在查詢活動天氣時傳送概略位置和時段。

### 設定

在同一台Mac上使用多個平台時，請指定一個主要平台，例如「把Codex設為主要平台」。所有跑步相關的對話、回饋、Garmin操作和排課都在這裡進行。通知平台可以看已準備好的晨報摘要、調整自己的晨報開關和時間、切換主要平台，也能向開發者提供意見。

在通知平台提出訓練問題時，教練會提醒你回主要平台，也可以說「把Claude設為主要平台」。切換會保留課表、Garmin行事曆及各平台的晨報設定。喵喵教練不會把原訊息存成回饋或轉送，請在新主要平台重新提出需求。若工具清單還沒更新，請開新對話或重開應用程式。

「晨報」只顯示目前平台的開關和時間。說「晨報改成早上6點半」，只會調整目前平台。想關閉另一個平台的晨報，請到那個平台設定。升級時各平台先沿用原本的設定，之後可分別調整。所有平台共用每日Garmin同步。Claude的聊天推送需要確認Cowork排程，Codex和Antigravity可在對話中調閱本機晨報。

在主要平台說「設定」，就能看到「我的訓練」、「Garmin」、「晨報」、「賽事天氣」、「使用平台」和「更多設定」。在「更多設定」裡可以管理本機資料、檢查軟體更新和開啟「意見與問題回報」。改用另一種語言對話後，晨報也會跟著調整。單純貼上外文書名不會改變語言。

連上Garmin前排好的課會留在Mac。安排較長的課表時，喵喵教練會告訴你Garmin Connect已確認幾堂，還有幾堂待處理。排課中斷時可以問「上次整季課表排到哪裡了？」

你可以建立手動備份、確認影響範圍後還原，或選擇要匯出的資料。清除目前的訓練資料會保留獨立副本、設定和Garmin端紀錄，下次同步可能重新匯入活動。舊版復原副本仍可能含有位置資料。

本機診斷紀錄只含教練版本、平台和回報代碼。可以直接說「顯示診斷紀錄」或「清除診斷紀錄」，也能分別關閉紀錄和回報邀請。喵喵教練不會自動傳送紀錄給開發者。

### 意見與問題回報

在任何平台說「我想給開發者建議」或「幫我回報問題」，喵喵教練會整理一段摘要給你確認。也可以直接開啟[Google表單](https://docs.google.com/forms/d/e/1FAIpQLSeP8yAGAmZRwgJZutWQJpXbOKaVwF4Vv58JYqlc0jgqbsStDw/viewform?usp=dialog)，六個欄位都可以留白。

經你確認後，連結可預填摘要、教練版本和AI平台。「診斷代碼」只在有對應代碼時才會預填。預填內容可能留在瀏覽器紀錄中。姓名和Email由你自行決定是否在表單填寫。最後請檢查內容並自行送出。

想公開討論也可以建立[GitHub Issue](https://github.com/zitotw/Run-with-Mew/issues/new)。你的GitHub帳號和內容都會公開。請勿附上聯絡方式、個人課表、健康資料、登入資訊或敏感的資安細節。

### 更新、資料與移除

喵喵教練每月1日檢查新版，錯過時會在下次執行時補查。若連線失敗，當月最多再試3次。你可以隨時請教練查詢、指定要更新的平台，一般更新可以延後或略過。教練會等你同意才安裝。如果舊版無法安全使用資料，請先更新並重開受影響的平台再繼續。

共用同一份課表的各平台都需要v0.9.23以上，且權限與資料格式相容。若有平台仍在執行不相容的舊版，教練會先暫停訓練、同步和晨報。說「查看各平台版本」就能知道哪個平台要更新，哪個只要重開。不再使用的平台可以解除安裝，課表和訓練紀錄會保留。舊版若顯示資料損壞，請先關閉舊版，用新版核對，別急著還原。版本不同但相容時只會提醒。

升級前請先關閉從其他資料夾手動啟動的舊版，這些程序可能不會出現在版本清單。安裝程式會另存復原備份。更新後，請重開選定的應用程式，在新對話確認實際載入的版本。驗證失敗時，教練會先核對資料再嘗試復原。若其他平台剛修改過資料，會保留兩份紀錄供核對。

個人課表與晨報存在`~/Library/Application Support/MarathonCoach/personal/`。同一層的`garmin/`和`runtime/`分別存放Garmin元件和腳本安裝的程式。舊版可能另有`demo/`資料夾存放範例資料。說「中斷Garmin連線」可以移除本機登入憑證。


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

