"""Create or check a release report. Only aggregate results belong in Git."""
import argparse
from pathlib import Path
import re

from grade import BANK, HOSTS, TRIALS, trials_per_host

ROOT = Path(__file__).resolve().parents[1]
FIRST = 'v0.9.23'
VERSION = r'v(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)'
REQUIREMENTS = tuple(f'R{i:02}' for i in range(1, 16))
# Only the live portion can be outstanding. Offline evidence is always required.
LIVE_CHECKS = frozenset({'R04', 'R07', 'R08', 'R09', 'R10', 'R11', 'R12', 'R13'})
BETA = '公開測試版'
STABLE = '穩定版'
CLEANUP = ('檢查範圍與發現', '清理結果與保留理由', '開發及測試功能隔離', '回歸驗證依據')
SCENARIOS = tuple(f'B{i:02}' for i in range(1, 13))
RESOURCES = (
    '啟動、今日查詢、同步、改課的中位及最慢時間（毫秒）',
    '記憶體峰值、資料檔及備份容量（MiB）',
    '各服務的請求數、傳輸量、重複及重試次數',
    '必答問題、欄位、確認步驟、通知及中斷後重述次數',
    '啟動指令及工具定義用量、方案限制',
    '判斷差異、限制遺漏與未授權操作',
)


def metric_keys():
    for scenario in SCENARIOS:
        if scenario == "B03":
            yield scenario, "B03-shared"
            continue
        for host in HOSTS:
            key = f"{scenario}-{host}"
            if scenario in ("B05", "B06"):
                yield scenario, key + "-primary"
                yield scenario, key + "-notification"
            else:
                yield scenario, key
        if scenario == "B12":
            yield scenario, "B12-mixed"


def tier(tag):
    return BETA if tag.startswith('v0.') else STABLE


def template(tag):
    checks = '\n'.join(f'| {key} | 待驗證 | — |' for key in REQUIREMENTS)
    cleanup = '\n'.join(f'- {key} —' for key in CLEANUP)
    hosts = '\n'.join(f'| {host} | — | — | — |' for host in HOSTS)
    metrics = '\n'.join(f'| {key} |' + ' — |' * 8 for _, key in metric_keys())
    resources = '\n'.join(f'| {key} | — | — | — |' for key in RESOURCES)
    return f"""# Coach Mew {tag} 發布驗收

依[固定要求](REQUIREMENTS.md)及[量測規格](BENCHMARKS.md)填寫。破折號代表未填。每一列均須核對同一份ZIP。

- 候選版本 {tag}
- 驗收層級 {tier(tag)}
- 已知阻斷問題 —
- ZIP SHA-256 —
- 對照版本 {'首次基準' if tag == FIRST else '—'}
- 對話範圍 full
- 題庫版本 {BANK}
- 固定主要平台七天 —

## 發布前

| 編號 | 狀態 | 證據摘要或未完成原因 |
| --- | --- | --- |
{checks}

## 舊程式與檔案清理

{cleanup}

## 真實對話

| 平台 | 應用程式版本及模型 | 通過筆數 | 連續八天驗收 |
| --- | --- | --- | --- |
{hosts}

## 量測

| 情境與平台 | 輸入Token | 輸出Token | 工具呼叫 | 回傳B | 對話輪數 | 上版總Token | 上版回傳B | 差異及處理 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
{metrics}

## 比較條件與資源紀錄

填寫測試日期、Mac與軟體環境、合成資料版本、舊版來源、變更範圍及加測理由。未提供的數據標未知並說明限制。

| 指標 | 上一版 | 本版 | 差異及處理 |
| --- | --- | --- | --- |
{resources}

## 發布後

待核對正式標籤、提交、工作流程、唯一ZIP與下載雜湊、乾淨安裝及舊版更新結果。
"""


def check(condition, message):
    if not condition:
        raise ValueError(message)


def number(value):
    check(re.fullmatch(r'0|[1-9][0-9]{0,14}', value), 'Expected a non-negative integer')
    return int(value)


def filled(text):
    return bool(text) and text.lower() not in ('—', '-', 'n/a', 'todo', '待驗證', '待填', '未知', '未完成', '待實測', '失敗')


def check_metric(row, first, scenario):
    incoming, outgoing, calls, size, turns, previous, old_size, note = row
    calls, turns = number(calls), number(turns)
    size = number(size)
    unknown = incoming == outgoing == '未知'
    total = None if unknown else number(incoming) + number(outgoing)
    if scenario == 'B03':
        check(total == 0 and calls == turns == size == 0 and note.startswith('純本機'),
              'Unchanged background sync must not invoke AI or return tools to a model')
    elif unknown:
        check(filled(note), 'Explain why token counts are unavailable')
    else:
        check(total > 0, 'Expected a measured interaction or explicitly unknown tokens')
    if scenario != 'B03':
        check(turns > 0 and calls > 0 and size > 0, 'No recorded interaction')
    if first:
        check(previous == old_size == '無基準', 'Do not invent a previous measurement')
        return
    previous = None if previous == '未知' else number(previous)
    old_size = number(old_size)
    if previous is None:
        check(filled(note), 'Explain missing prior tokens')
    # Compare like with like. Bytes never represent token counts.
    now, before = (size, old_size) if total is None or previous is None else (total, previous)
    if now * 100 > before * 120:
        check(note.startswith('複核通過。') and filled(note[5:]), 'Pause release until regression is reviewed')
    elif now * 100 > before * 110:
        check(note.startswith('必要性。') and filled(note[4:]), 'Document the tradeoff')
    elif now * 100 > before * 105:
        check(filled(note), 'Explain the increase')


def validate(report, tag, digest):
    check(re.fullmatch(VERSION, tag) and re.fullmatch('[a-f0-9]{64}', digest), 'Invalid candidate identity')
    check(report.startswith(f'# Coach Mew {tag} 發布驗收\n'), 'Wrong report title or version')

    def field(key):
        values = re.findall(r'^- ' + re.escape(key) + r' (.+)$', report, re.M)
        check(len(values) == 1, f'Missing or duplicate field {key}')
        return values[0].strip()

    check(field('候選版本') == tag and field('ZIP SHA-256') == digest, 'Report does not match candidate ZIP')
    check(field('驗收層級') == tier(tag), 'Release tier must match the version')
    check(field('已知阻斷問題') == '無', 'Unresolved or unreviewed release blockers')
    check(field('題庫版本') == BANK, 'Review with the current scenario bank')
    suite = field('對話範圍')
    check(suite in TRIALS and (tag != FIRST or suite in ('full', 'deep')), 'Wrong dialogue suite')
    prior = field('對照版本')
    first = tag == FIRST and prior == '首次基準'
    if not first:
        check(re.fullmatch(VERSION, prior) and tuple(map(int, prior[1:].split('.'))) <
              tuple(map(int, tag[1:].split('.'))), 'Expected an earlier baseline version')
    # Earlier candidate logs may contain tables with the same IDs.
    parts = re.split(r'^## 發布前$', report, flags=re.M)
    check(len(parts) == 2 and len(re.findall(r'^## 發布後$', report, re.M)) == 1
          and '\n## 發布後\n' in parts[1], 'Expected one pre-release evidence section')
    rows = {}
    for line in parts[1].partition('\n## 發布後\n')[0].splitlines():
        if not line.startswith('|') or not line.endswith('|'):
            continue
        key, *values = [part.strip() for part in line[1:-1].split('|')]
        if key in HOSTS or key in RESOURCES or re.match(r'^[RB]\d', key):
            check(key not in rows, f'Duplicate row {key}')
            rows[key] = values

    def take(key, width):
        row = rows.pop(key, [])
        check(len(row) == width, f'Missing or malformed row {key}')
        return row

    deferred = set()
    for key in REQUIREMENTS:
        status, proof = take(key, 2)
        if status == '隔離通過':
            evidence, _, pending = proof.partition('。待實測 ')
            check(tier(tag) == BETA and key in LIVE_CHECKS and filled(evidence.strip()) and filled(pending.strip()),
                  f'Invalid live deferral or missing isolated evidence for {key}')
            deferred.add(key)
        else:
            check(status == '通過' and filled(proof) and '。待實測 ' not in proof,
                  f'Missing approval or evidence for {key}')
    for key in CLEANUP:
        check(filled(field(key)), f'Incomplete R15 review: {key}')
    for key in RESOURCES:
        old, new, note = take(key, 3)
        check((old == '無基準') == first and new != '無基準', f'Wrong baseline for {key}')
        check(all(filled(v) or (v == '未知' and filled(note)) for v in (old, new)),
              f'Missing comparison for {key}')
    for host in HOSTS:
        model, count, continuity = take(host, 3)
        if 'R07' in deferred and [model, count, continuity] == ['待實測', '—', '待實測']:
            continue
        check(filled(model) and number(count) == trials_per_host(suite), f'Incomplete real dialogue review for {host}')
        check(continuity == '通過' or (suite == 'core' and continuity == '不適用'),
              f'Missing continuity review for {host}')
    stable = field('固定主要平台七天')
    check(stable == '通過' or (suite == 'core' and stable == '不適用')
          or ('R07' in deferred and stable == '待實測'), 'Missing fixed-role week')
    for scenario, key in metric_keys():
        try:
            row = take(key, 8)
            if scenario != 'B03' and 'R11' in deferred and row == ['—'] * 7 + ['待實測']:
                continue
            if tier(tag) == STABLE:
                check('未知' not in row[:2], 'Stable releases require measured tokens')
            check_metric(row, first, scenario)
        except ValueError as err:
            raise ValueError(f'{key} {err}') from err
    check(not rows, 'Unexpected evidence rows')
    return sorted(deferred)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tag')
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--init', action='store_true')
    group.add_argument('--sha256')
    args = parser.parse_args()
    if not re.fullmatch(VERSION, args.tag):
        parser.error('Expected vX.Y.Z')
    path = ROOT / 'docs' / f'validation-{args.tag}.md'
    if args.init:
        with path.open('x', encoding='utf-8') as output:
            output.write(template(args.tag))
        print(path)
        return
    try:
        deferred = validate(path.read_text(encoding='utf-8'), args.tag, args.sha256)
    except (ValueError, OSError) as err:
        parser.error(str(err))
    print(tier(args.tag), args.tag, args.sha256)
    if deferred:
        print('隔離測試通過，實機待驗證', ', '.join(deferred))


if __name__ == '__main__':
    main()
