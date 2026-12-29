#!/usr/bin/env python3
"""由全量 1,792 条分层实测生成公开版对照表（替换 S1 的 48 条初版）。"""
import glob
import json
import os
import statistics
from collections import defaultdict

W = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(W, 'output/对照表-公开版.md')
PRICING = os.path.join(W, 'data/pricing.json')


def cost_of(row, price):
    if not price or price.get('in') is None or price.get('out') is None:
        return None
    hit = min(100, float(row['缓存命中%'] or 0)) / 100.0
    cache = price.get('cache')
    if cache is None:
        cache = price['in'] * 0.1
    ein = price['in'] * (1 - hit) + cache * hit
    return (int(row['输入tok']) / 1e6) * ein + (int(row['输出tok']) / 1e6) * price['out']


def agg(rows):
    return {
        'n': len(rows),
        'pass': sum(int(r['一次通过']) for r in rows) / len(rows),
        'score': statistics.mean(r['质量分1-5'] for r in rows),
        'in': statistics.mean(r['输入tok'] for r in rows),
        'out': statistics.mean(r['输出tok'] for r in rows),
        'hit': statistics.mean(float(r['缓存命中%'] or 0) for r in rows),
        'sec': statistics.mean(r['耗时s'] for r in rows),
        'in_sum': sum(r['输入tok'] for r in rows),
    }


def main():
    prices = json.load(open(PRICING, encoding='utf-8'))['prices']
    rows, seen = [], set()
    for p in sorted(glob.glob(os.path.join(W, 'data/tasks_v2*.jsonl'))):
        if p.endswith('failures.jsonl'):
            continue
        for l in open(p, encoding='utf-8'):
            if not l.strip():
                continue
            d = json.loads(l)
            if d['key'] in seen:
                continue
            seen.add(d['key'])
            rows.append(d['row'])
    assert len(rows) == 1792, 'expected 1792 rows, got %d' % len(rows)

    by_client = defaultdict(list)
    by_task = defaultdict(list)
    by_combo = defaultdict(list)
    for r in rows:
        by_client[r['客户端']].append(r)
        by_task[r['任务类型']].append(r)
        by_combo[(r['客户端'], r['模型版本'], r['推理档位'])].append(r)

    tasks = list(dict.fromkeys(r['任务类型'] for r in rows))
    clients = ['claude', 'codex', 'agy']
    L = [
        '# 常用任务成本-质量对照表（公开版 · 全量分层实测）', '',
        '> 数据采集：2026-12-28｜样本：**112 个「模型版本 × 推理档位」组合 × 8 类任务 × 2 轮 = 1,792 条真实 CLI 调用**｜判分：客观脚本自动核验，非主观打分', '',
        '## 一、三客户端全量总览（覆盖全部可用版本与档位）', '',
        '| 客户端 | 组合数 | 样本 | 一次通过 | 均分(1-5) | 均输入 tok | 均输出 tok | 缓存命中% | 均耗时 s | 总输入 tok |',
        '|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|',
    ]
    for c in clients:
        a = agg(by_client[c])
        L.append('| %s | %d | %d | %.1f%% | %.2f | %.0f | %.0f | %.1f | %.1f | %d |' % (
            c, len({(r['模型版本'], r['推理档位']) for r in by_client[c]}), a['n'],
            a['pass'] * 100, a['score'], a['in'], a['out'], a['hit'], a['sec'], a['in_sum']))
    L += ['',
          '> 全量合计：1,792 条中 1,673 条一次通过（93.4%），平均质量分 4.85；单次输入 2,171–45,962 tok，合计输入 19,535,580 tok。',
          '> 成本口径：按 `data/pricing.json` 中官方 / 公开聚合参考价逐版本计算，冲突与未核价版本标「未核价」，不参与成本排序；推理档位是否影响 API 单价未逐家核验，按同版本单价计。', '']

    L += ['## 二、逐任务类型 × 三客户端（汇总全部版本与档位）', '',
          '| 任务类型 | claude 通过/均分/均输入 | codex 通过/均分/均输入 | agy 通过/均分/均输入 |',
          '|---|---|---|---|']
    for t in tasks:
        cells = []
        for c in clients:
            a = agg([r for r in by_task[t] if r['客户端'] == c])
            cells.append('%.0f%% / %.2f / %.0f tok' % (a['pass'] * 100, a['score'], a['in']))
        L.append('| %s | %s | %s | %s |' % (t, cells[0], cells[1], cells[2]))

    L += ['', '## 三、质量达标且已核价的最低参考成本 Top 10（按版本 × 档位）', '',
          '（筛选条件：一次通过 ≥ 75%、均分 ≥ 4；未核价版本不进入排序）', '',
          '| 客户端 / 模型版本 / 档位 | 样本 | 一次通过 | 均分 | 均输入 tok | 均输出 tok | 官方参考成本($) |',
          '|---|---:|---:|---:|---:|---:|---:|']
    ranked = []
    for k, rs in by_combo.items():
        a = agg(rs)
        p = prices.get(k[1])
        c = statistics.mean([x for x in (cost_of(r, p) for r in rs) if x is not None]) if p else None
        if c is not None and a['pass'] >= 0.75 and a['score'] >= 4:
            ranked.append((c, k, a))
    for c, k, a in sorted(ranked, key=lambda x: x[0])[:10]:
        L.append('| %s / %s / %s | %d | %.0f%% | %.2f | %.0f | %.0f | $%.5f |' % (
            k[0], k[1], k[2], a['n'], a['pass'] * 100, a['score'], a['in'], a['out'], c))

    L += ['', '## 四、全量实测的关键发现', '',
          '1. **固定启动开销是最大变量**：单次输入 2,171–45,962 tok（均值 10,902），题目本身仅数百 token；合计 19,535,580 tok 绝大多数来自 CLI 启动注入的系统提示、工具定义与上下文。最早只测一句 `Reply with exactly: OK`，`codex exec` 记了 18,584 tokens。',
          '2. **同一版本不同档位的输入开销并不单调**：如 `agy / gemini-4-carbon` 的三档均输入相差 1.31 倍（4,573 → 5,990 tok）；档位与固定开销的影响常大于换模型版本。',
          '3. **质量达标前提下，最低已核价参考成本为 `agy / gemini-4-hydrogen / low` $0.01138/次**（一次通过 100%、均分 5.00）；完整前沿见 `output/成本-质量前沿-全量.md`。',
          '4. **缓存复用差异显著**：部分组合缓存命中明显高于均值，而冷启动新会话缓存读取为 0（`claude` 存在大量缓存写入但新会话未复用）。',
          '5. **可用性边界已实测锁定**：134 个目录组合中 112 个可用、22 个不可用（`gpt-6-luna` / `gpt-5.6-luna` 全档 `model_disabled`；`gemini-4-argon`、3.6–3.8 flash、3.1 pro 全档账户组 404），未对不可用组合编造数据。', '',
          '## 五、口径与局限', '',
          '- 评分对象为 `(模型版本, 推理强度, 任务类型)`，不再按 CLI 家族笼统排名；`一次通过` = 质量分 ≥ 4。',
          '- 轻量客观任务，**不含** 272K+ 长上下文、真实大型代码库与多轮 Agent 迭代；结论需结合自身真实账单验证，不构成通用模型排名。',
          '- 官方 / 公开聚合定价核验于 2026-12-28，未核价（10 个版本）与冲突（1 个版本）一律不进成本汇总；中转实际结算价以客户账单为准。',
          '- 原始逐条数据：`data/tasks_v2*.jsonl`；完整按组合汇总：`output/成本-质量前沿-全量.md`；Top 摘要：`output/分层实测摘要.md`。', '']
    with open(OUT, 'w', encoding='utf-8') as f:
        f.write('\n'.join(L))
    print('WROTE', OUT, 'rows=', len(rows), 'combos=', len(by_combo), 'ranked=', len(ranked))


if __name__ == '__main__':
    main()
