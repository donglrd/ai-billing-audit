#!/usr/bin/env python3
"""P4: 由全量实测数据生成按 (版本, 档位) 的成本-质量前沿报告。"""
import glob
import json
import os
import statistics
from collections import defaultdict

W = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JSONL = os.path.join(W, 'data/tasks_v2.jsonl')
PRICING = os.path.join(W, 'data/pricing.json')
OUT = os.path.join(W, 'output/成本-质量前沿-全量.md')


def cost_of(row, price):
    if not price or price.get('in') is None or price.get('out') is None:
        return None
    hit = min(100, float(row['缓存命中%'] or 0)) / 100.0
    cin = price['in']
    cache = price.get('cache')
    if cache is None:
        cache = cin * 0.1
    ein = cin * (1 - hit) + cache * hit
    return (int(row['输入tok']) / 1e6) * ein + (int(row['输出tok']) / 1e6) * price['out']


def main():
    files = [p for p in sorted(glob.glob(os.path.join(W, 'data/tasks_v2*.jsonl')))
             if not p.endswith('failures.jsonl')]
    rows, seen = [], set()
    for p in files:
        for l in open(p, encoding='utf-8'):
            if not l.strip():
                continue
            d = json.loads(l)
            k = d.get('key')
            if k and k in seen:
                continue
            if k:
                seen.add(k)
            rows.append(d['row'])
    prices = json.load(open(PRICING, encoding='utf-8'))['prices']
    groups = defaultdict(list)
    for r in rows:
        key = (r['客户端'], r['模型版本'], r['推理档位'])
        groups[key].append(r)

    lines = ['# 全量成本-质量前沿（按模型版本 × 推理档位）', '',
             '> 样本：%d 条实测｜组合：%d 个｜生成日期：2026-12-28' % (len(rows), len(groups)), '',
             '> 成本口径：官方参考价（短上下文标准价，USD/1M）；未核价或冲突版本标「未核价」，不进入成本汇总。',
             '> 推理档位是否影响 API 单价尚未逐家核验，当前按同版本单价计算；中转实际结算价以客户账单为准。', '',
             '## 一、全组合汇总（按一次通过率降序）', '',
             '| 客户端 | 模型版本 | 档位 | 样本 | 一次通过 | 均分 | 均输入tok | 均输出tok | 缓存命中% | 均耗时s | 官方参考成本($) | 定价置信 |',
             '|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|']
    summary = []
    for key, rs in groups.items():
        client, ver, eff = key
        p = prices.get(ver)
        costs = [cost_of(r, p) for r in rs]
        costs = [c for c in costs if c is not None]
        rec = {
            'client': client, 'version': ver, 'effort': eff, 'n': len(rs),
            'pass_rate': sum(int(r['一次通过']) for r in rs) / len(rs),
            'score': statistics.mean(int(r['质量分1-5']) for r in rs),
            'in_tok': statistics.mean(int(r['输入tok']) for r in rs),
            'out_tok': statistics.mean(int(r['输出tok']) for r in rs),
            'hit': statistics.mean(float(r['缓存命中%'] or 0) for r in rs),
            'sec': statistics.mean(float(r['耗时s'] or 0) for r in rs),
            'cost': statistics.mean(costs) if costs else None,
            'conf': p.get('conf') if p else 'unpriced',
        }
        summary.append(rec)
    summary.sort(key=lambda x: (-x['pass_rate'], -x['score'], x['cost'] if x['cost'] is not None else 1e9))
    for x in summary:
        cs = '%.5f' % x['cost'] if x['cost'] is not None else '未核价'
        lines.append('| %s | %s | %s | %d | %.0f%% | %.2f | %.0f | %.0f | %.1f | %.1f | %s | %s |' %
                     (x['client'], x['version'], x['effort'], x['n'], x['pass_rate'] * 100,
                      x['score'], x['in_tok'], x['out_tok'], x['hit'], x['sec'], cs, x['conf']))

    lines += ['', '## 二、按任务类型的成本-质量前沿（质量达标下成本最低）', '']
    by_task = defaultdict(list)
    for r in rows:
        by_task[r['任务类型']].append(r)
    for task, rs in sorted(by_task.items()):
        sub = defaultdict(list)
        for r in rs:
            sub[(r['客户端'], r['模型版本'], r['推理档位'])].append(r)
        cands = []
        for (cl, ver, eff), s in sub.items():
            p = prices.get(ver)
            cs = [cost_of(r, p) for r in s]
            cs = [c for c in cs if c is not None]
            pr = sum(int(r['一次通过']) for r in s) / len(s)
            sc = statistics.mean(int(r['质量分1-5']) for r in s)
            cands.append((statistics.mean(cs) if cs else None, pr, sc, cl, ver, eff, len(s)))
        ok = sorted([c for c in cands if c[0] is not None and c[1] >= 0.75 and c[2] >= 4], key=lambda c: c[0])
        lines.append('### %s' % task)
        lines.append('')
        if ok:
            lines.append('| 排名 | 客户端 | 模型版本 | 档位 | 一次通过 | 均分 | 官方参考成本($) |')
            lines.append('|---:|---|---|---|---:|---:|---:|')
            for i, c in enumerate(ok[:5], 1):
                lines.append('| %d | %s | %s | %s | %.0f%% | %.2f | %.5f |' %
                             (i, c[3], c[4], c[5], c[1] * 100, c[2], c[0]))
        else:
            lines.append('当前无「质量达标且已核价」的组合。')
        lines.append('')

    lines += ['## 三、口径与局限', '',
              '- 质量分与一次通过由 `scripts/run_benchmark.py` 的客观脚本判定，详见 `data/benchmark_tasks.json`。',
              '- 不支持的组合已在 P1 探测阶段排除；异常或超时行保留在原始 JSONL 并标 `状态=异常`。',
              '- 未核价 / 定价冲突版本不进入成本排序，完整定价来源见 `data/pricing.json`。',
              '- 本基准为轻量客观任务，结论需结合真实账单与业务约束验证。']
    with open(OUT, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    print('rows=%d groups=%d -> %s' % (len(rows), len(groups), OUT))


if __name__ == '__main__':
    main()
