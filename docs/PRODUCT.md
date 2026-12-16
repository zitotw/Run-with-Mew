# Coach Mew產品決策

跑者明確要求與已儲存的偏好優先。變更產品決策時同步修改相應測試。

| 範圍 | 驗收行為 | 測試入口 |
| --- | --- | --- |
| 初次使用 | 中文自稱喵喵教練，其他語言自稱Coach Mew。依使用者要求或當下語言回答。可先提問或記錄賽事。排週課表只需可跑時段，Garmin與賽事可選。 | test_onboarding.py、scenarios.json |
| 改課 | 試排可存草稿，保留正式課表與遠端。正式生成直接儲存，預設同步Garmin Connect。尊重只改本機、關閉發布及已完成紀錄。單次改期不改長期偏好。 | test_weekly_planning.py、test_publication.py |
| 發布 | 保留課程身分與未知寫入狀態。分別回報Garmin Connect與手錶，沒有收件證據時明示未知。 | test_publication.py |
| 活動 | 首次含今天共365天。日常同步從今天往前6日和上次完整查詢結束日前一日中較早的日期開始。失敗或指定區間補查不能推進例行完整查詢日期。 | test_calendar_review.py、test_regressions.py |
| 判讀 | 分開判讀昨天原計畫、實跑、已記錄RPE與今日恢復。查無活動保留未知。優先沿用Garmin心率區間，尊重自訂區間及感測器更正。 | test_insights.py、test_calendar_review.py |
| 週回顧 | 上週依當地週一至週日逐日比較，保留調課、活動配對、自述跳過與待配對。近期跑量看滾動趨勢。 | test_calendar_review.py |
| 書籍與研究 | 保留閱讀範圍和適用條件。區分書目、摘要、已核對段落與教練個別調整。 | test_evidence_review.py、test_coaching_workflow.py |
| 晨報 | 初始設定預設開啟，每天當地04:00，以設定時的對話語言為預設。尊重退出。Mac需能執行工作。分別追蹤準備、聊天投遞和收件確認。 | test_morning.py |
| 更新 | 當地每月1日一般對話與晨報共用一次自動檢查紀錄。手動查詢不受限制。只在要求時升級，重開確認後回報新版生效。 | test_updates.py、test_morning.py |
| 桌面版 | 同一份ZIP支援Mac上的Codex、Claude Desktop和Antigravity。三個入口共用同一份跑者資料。解除註冊保留紀錄。 | installer.test.cjs、desktop-hosts.test.cjs |
