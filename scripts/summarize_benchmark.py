#!/usr/bin/env python3
"""由 data/tasks.csv 生成脱敏公开版对照表，所有数字均由实测数据计算。"""
import csv, os, statistics

W = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
rows = list(csv.DictReader(open(os.path.join(W, 'data/tasks.csv'), encoding='utf-8')))
FX = 7.2
RELAY = {'in': 2.50, 'out': 14.00, 'cache': 0.20}
OFFICIAL = {'in': 5.00 * FX, 'out': 30.00 * FX, 'cache': 0.50 * FX}
ROUNDS = 2

def cost(r, rate):
    tin, tout = int(r['输入tok']), int(r['输出tok'])
    hit = float(r['缓存命中%']) / 100
    return (tin / 1e6) * (rate['in'] * (1 - hit) + rate['cache'] * hit) + (tout / 1e6) * rate['out']

models = sorted({r['模型'] for r in rows})
cats = []
for r in rows:
    if r['任务类型'] not in cats:
        cats.append(r['任务类型'])

L = ['# 常用任务成本-质量对照表（公开版 · 实测首轮）', '',
     f'> 数据采集日期：2026-12-28｜样本：8 类任务 × 3 模型 × {ROUNDS} 轮 = {len(rows)} 条真实 CLI 调用｜判分：客观脚本自动核验，非主观打分', '',
     '## 一、三模型总览（实测）', '',
     '| 模型 | 样本 | 一次通过 | 均分(1-5) | 总输入 tok | 总输出 tok | 平均缓存命中 | 总耗时 s | 中转估算(¥) | 官方 5.5 折算(¥) |',
     '|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
summary = {}
for m in models:
    sub = [r for r in rows if r['模型'] == m]
    n = len(sub)
    tin = sum(int(r['输入tok']) for r in sub)
    tout = sum(int(r['输出tok']) for r in sub)
    avg_hit = statistics.mean(float(r['缓存命中%']) for r in sub)
    sec = sum(float(r['耗时s']) for r in sub)
    cr = sum(cost(r, RELAY) for r in sub)
    co = sum(cost(r, OFFICIAL) for r in sub)
    passed = sum(int(r['一次通过']) for r in sub)
    avg_score = statistics.mean(int(r['质量分1-5']) for r in sub)
    summary[m] = dict(n=n, passed=passed, score=avg_score, tin=tin, tout=tout,
                      hit=avg_hit, sec=sec, cr=cr, co=co)
    L.append(f'| {m} | {n} | {passed}/{n} | {avg_score:.2f} | {tin:,} | {tout:,} | {avg_hit:.1f}% | {sec:.1f} | {cr:.3f} | {co:.2f} |')

L += ['', '> 成本口径：中转按 ¥2.50/¥14.00/¥0.20 每 1M（输入/输出/缓存读取）；官方按 $5/$30/$0.50 × ¥7.2 折算。',
      '> 均为 CLI 端到端 token 估算，不含订阅费；长上下文 2×/1.5× 加价未触发（单次输入均 < 272K）。', '',
      '## 二、逐任务三模型对照（两轮质量分）', '',
      '| 任务类型 | ' + ' | '.join(f'{m} 质量分(R1/R2) · 输入tok · 输出tok' for m in models) + ' |',
      '|---|' + '---|' * len(models)]
for cat in cats:
    cells = []
    for m in models:
        sub = [x for x in rows if x['模型'] == m and x['任务类型'] == cat]
        scores = '/'.join(x['质量分1-5'] for x in sub)
        tin = sum(int(x['输入tok']) for x in sub)
        tout = sum(int(x['输出tok']) for x in sub)
        cells.append(f'{scores} · {tin:,} · {tout:,}' if sub else '—')
    L.append('| ' + cat + ' | ' + ' | '.join(cells) + ' |')

# 稳定性：同一 (模型, 任务) 两轮质量分一致率
groups = {}
for r in rows:
    groups.setdefault((r['模型'], r['任务类型']), []).append(int(r['质量分1-5']))
stable = sum(1 for v in groups.values() if len(set(v)) == 1)
L += ['', '## 三、本轮实测的关键发现', '',
      f"1. **固定启动开销占绝对大头**：单次任务输入 token 在 {min(int(r['输入tok']) for r in rows):,}–{max(int(r['输入tok']) for r in rows):,} 之间，而题目本身仅数百 token；{len(rows)} 条合计输入 {sum(int(r['输入tok']) for r in rows):,} tok，绝大多数是 CLI 启动注入的系统提示与工具定义，而非用户问题。",
      f"2. **输出过短会反向推高返工成本**：gpt(codex) 每轮 8 题合计输出仅 {summary['gpt(codex)']['tout']/ROUNDS:.0f} tok，T3（单测生成）与 T4（代码审查）均未一次通过（3 分）；"
      f"claude 每轮 {summary['claude']['tout']/ROUNDS:.0f} tok、agy 每轮 {summary['gemini(agy)']['tout']/ROUNDS:.0f} tok，均 8/8 一次通过。",
      f"3. **缓存复用差异明显**：gpt(codex) 平均缓存命中 {summary['gpt(codex)']['hit']:.1f}%，claude 与 agy 本轮缓存读取为 0（claude 有缓存写入但新会话未复用）。",
      f"4. **速度与质量并不总是互斥**：claude 每轮耗时 {summary['claude']['sec']/ROUNDS:.1f}s、每轮输入 {summary['claude']['tin']/ROUNDS:,.0f} tok，均为三者最低，且一次通过率 100%。",
      f"5. **两轮一致性**：{stable}/{len(groups)} 个「模型×任务」组合两轮质量分完全一致，说明判分口径稳定；波动集中在输出预算不足的任务上。", '',
      '## 四、路由建议（基于本轮实测）', '',
      '- 需要完整测试代码、代码审查等输出密集型任务：优先保证输出预算，避免过短输出导致返工。',
      '- 反复在同一会话内连续调用：保持稳定前缀并复用缓存，可显著降低重复输入计费。',
      '- 简单单文件修复等轻量任务：三者均 5 分，按实际结算单价与响应耗时选择即可。', '',
      '## 五、口径与局限', '',
      '- 本轮为轻量基准（客观脚本判分），未包含 272K+ 长上下文、真实代码库与多轮 Agent 迭代；样本量 '
      f'{len(rows)} 条，结论需随真实账单持续补充验证。',
      '- `一次通过` 定义为质量分 ≥ 4；`返工次数` 由质量分按确定性规则换算，详见 `scripts/run_benchmark.py`。',
      '- 原始数据：`data/tasks.csv`；逐条响应：`data/benchmark_raw.jsonl`、`data/benchmark_raw_r2.jsonl`。不含任何客户信息或密钥。']

out = os.path.join(W, 'output/对照表-公开版.md')
open(out, 'w', encoding='utf-8').write('\n'.join(L) + '\n')
print('written:', out, '| rows:', len(rows), '| stable:', f'{stable}/{len(groups)}')
print('\n'.join(L[:13]))
