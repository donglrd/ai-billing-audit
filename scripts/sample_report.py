#!/usr/bin/env python3
"""用 S1 真实 CLI 实测数据填出一份完整样例体检报告（验证 S3 模板与 SPEC 复算链路）。

严禁编造：所有数字来自 data/tasks.csv 与 data/pricing.json；
不宣称是真实客户账单，不把单日 CLI 实测外推为生产 API 账单。
"""
import csv
import json
import os
import statistics
from collections import defaultdict

W = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TASKS_CSV = os.path.join(W, 'data', 'tasks.csv')
PRICING = os.path.join(W, 'data', 'pricing.json')
OUT = os.path.join(W, 'output', '样例报告-S1实测.md')

# S1 采集时三个 CLI 的默认配置
DEFAULT_CFG = {
    'gpt(codex)': ('gpt-6.1-terra', 'medium', 'gpt-6.1-terra'),
    'claude': ('claude-opus-5-6', 'medium', 'claude-opus-5-6'),
    'gemini(agy)': ('gemini-4-carbon', 'default', 'gemini-4-carbon'),
}
# 中转参考单价（¥/1M，仅量级参考，非官方授权价）
RELAY = {'in': 2.50, 'out': 14.00, 'cache': 0.20}
FX = 7.2
LONG_CTX = 272000
# R3 目标档（固定口径，见 SPEC 第 5 节）
R3_TARGET = {'claude-opus-5-6': 'claude-sonnet-5-6'}


def cost_usd(model, in_tok, out_tok, cached_tok, prices):
    p = prices.get(model)
    if not p or p['in'] is None or p['out'] is None or p['conf'] not in ('official', 'aggregate'):
        return None
    lc = in_tok > LONG_CTX
    cin = p['in'] * (2 if lc else 1)
    cout = p['out'] * (1.5 if lc else 1)
    cr = p['cache'] if p['cache'] is not None else cin * 0.1
    hit = min(1.0, max(0.0, cached_tok / in_tok)) if in_tok else 0.0
    return (in_tok / 1e6) * (cin * (1 - hit) + cr * hit) + (out_tok / 1e6) * cout


def cost_cny(in_tok, out_tok, cached_tok):
    hit = min(1.0, max(0.0, cached_tok / in_tok)) if in_tok else 0.0
    return (in_tok / 1e6) * (RELAY['in'] * (1 - hit) + RELAY['cache'] * hit) + (out_tok / 1e6) * RELAY['out']


def main():
    rows = list(csv.DictReader(open(TASKS_CSV, encoding='utf-8')))
    prices = json.load(open(PRICING, encoding='utf-8'))['prices']
    for r in rows:
        r['input_tokens'] = int(r['输入tok'])
        r['output_tokens'] = int(r['输出tok'])
        hit_pct = float(r['缓存命中%'])
        r['cached_tokens'] = round(r['input_tokens'] * hit_pct / 100)
        r['mid'] = DEFAULT_CFG[r['模型']][2]
        r['cost_usd'] = cost_usd(r['mid'], r['input_tokens'], r['output_tokens'], r['cached_tokens'], prices)
        r['cost_cny'] = cost_cny(r['input_tokens'], r['output_tokens'], r['cached_tokens'])

    n = len(rows)
    tot_in = sum(r['input_tokens'] for r in rows)
    tot_out = sum(r['output_tokens'] for r in rows)
    tot_hit = sum(r['cached_tokens'] for r in rows)
    priced = [r for r in rows if r['cost_usd'] is not None]
    unpriced = [r for r in rows if r['cost_usd'] is None]
    tot_usd = sum(r['cost_usd'] for r in priced)
    tot_cny = sum(r['cost_cny'] for r in rows)

    lines = []
    A = lines.append
    A('# AI 账单体检报告 · 样例（S1 真实 CLI 实测数据）')
    A('')
    A('> **样例声明**：本报告使用 `data/tasks.csv` 的 48 条真实 CLI 实测作为演示输入，用于验证 `templates/体检报告.md` 与 SPEC v0.2 的复算链路。')
    A('> **不是真实客户账单**，不可将单日 CLI 实测外推为生产 API 账单；所有金额均可由原始 CSV 与 `data/pricing.json` 独立复算。')
    A('')
    A('## 0. 报告元信息')
    A('')
    A('| 项目 | 内容 |')
    A('|---|---|')
    A('| 客户（脱敏代号） | `DEMO-S1-CLI`（非客户，内部实测） |')
    A('| 账单周期 | 2026-12-28 ~ 2026-12-28（D = 1 天） |')
    A('| 数据粒度 | `request`（逐请求明细，无 `request_id` 与 `timestamp`） |')
    A('| 数据来源 | 本地三 CLI 客观基准实测 `data/tasks.csv` |')
    A('| 币种与汇率 | USD 核价 / CNY 中转参考；¥7.2 = $1 |')
    A('| 定价核验日期 | 2026-12-28（`data/pricing.json`） |')
    A('| 报告日期 | 2026-12-28 |')
    A('')
    A('## 1. 账单概览')
    A('')
    A('### 1.1 总量')
    A('')
    A('| 指标 | 数值 |')
    A('|---|---:|')
    A('| 总请求数 | %d |' % n)
    A('| 总输入 tokens（含缓存命中） | %s |' % format(tot_in, ','))
    A('| 其中缓存命中 tokens | %s（命中率 %.1f%%） |' % (format(tot_hit, ','), tot_hit / tot_in * 100))
    A('| 缓存写入 tokens | 未提供（跳过 R6） |')
    A('| 总输出 tokens | %s |' % format(tot_out, ','))
    A('| 账单实际总费用 | 不适用（CLI 实测无账单金额） |')
    A('| 按 SPEC 公式复算总费用 | $%.4f（已核价 %d 行）/ 中转参考 ¥%.4f（%d 行） |' % (tot_usd, len(priced), tot_cny, n))
    A('| 计费口径不符 | 0 行（无账单自带 cost 可比对） |')
    A('')
    A('> **关键发现**：%d 条请求平均输入 %s tok，而基准题目本身仅数百 token；绝大多数输入是 CLI 启动注入的系统提示与工具定义，属客户端固定开销，不能归因到模型版本或推理档位。' %
      (n, format(round(tot_in / n), ',')))
    A('')
    A('### 1.2 按模型版本分布')
    A('')
    A('| 模型 ID | 推理档位 | 请求数 | 输入 tok | 输出 tok | 缓存命中率 | 一次通过 | 核价复算($) | 单价核价状态 |')
    A('|---|---|---:|---:|---:|---:|---:|---:|---|')
    for cli, (ver, eff, mid) in DEFAULT_CFG.items():
        s = [r for r in rows if r['模型'] == cli]
        p = prices.get(mid, {})
        usd = sum(r['cost_usd'] for r in s if r['cost_usd'] is not None)
        conf = p.get('conf', 'unpriced')
        status = '已核价(官方)' if conf == 'official' else ('已核价(聚合)' if conf == 'aggregate' else '未核价')
        A('| `%s` | %s | %d | %s | %s | %.1f%% | %d/%d | %.4f | %s |' %
          (mid, eff, len(s), format(sum(r['input_tokens'] for r in s), ','),
           format(sum(r['output_tokens'] for r in s), ','),
           sum(r['cached_tokens'] for r in s) / sum(r['input_tokens'] for r in s) * 100,
           sum(int(r['一次通过']) for r in s), len(s), usd, status))
    A('')
    A('### 1.3 按任务类型分布')
    A('')
    A('| 任务类型 | 请求数 | 输入 tok | 输出 tok | 中转参考(¥) | 分类依据 |')
    A('|---|---:|---:|---:|---:|---|')
    cats = []
    for r in rows:
        if r['任务类型'] not in cats:
            cats.append(r['任务类型'])
    for c in cats:
        s = [r for r in rows if r['任务类型'] == c]
        A('| %s | %d | %s | %s | %.4f | 基准标签 |' %
          (c, len(s), format(sum(r['input_tokens'] for r in s), ','),
           format(sum(r['output_tokens'] for r in s), ','), sum(r['cost_cny'] for r in s)))
    A('')
    A('## 2. 异常项清单（按规则扣减顺序）')
    A('')
    A('> 扣减顺序 `R5 → R1 → R2 → R6 → R3 → R4 → R7`，每条在上一步剩余基数上计算，禁止重复累加。')
    A('> 本数据集为 CLI 实测：无 `request_id`、无 `timestamp`、无 `cache_write_tokens`，故 R5/R6 跳过；单次输入均 < 272K，R1 零命中；每类每模型仅 2 条样本，R7 跳过。')
    A('')
    base = tot_usd
    # R1
    r1 = [r for r in priced if r['input_tokens'] > LONG_CTX]
    A('| 1 | R1 `LONG_CTX_SPIKE` | `input>272K` | %d | $%.4f | $0.0000 | $%.4f | 高 | 无 |' % (len(r1), base, base))
    # R2
    r2 = [r for r in priced if r['cached_tokens'] / r['input_tokens'] < 0.2] if priced else []
    monthly_in = tot_in * 30
    A('| 2 | R2 `CACHE_LOW_HIT` | 月输入估算 %s ≥ 5M 且命中率 < 20%%；无同前缀历史样本，故 `h*=0` | %d | $%.4f | $0.0000（仅提示，需实测） | $%.4f | 中 | 是否存在稳定前缀可缓存 |' %
      (format(monthly_in, ','), len(r2), base, base))
    # R6
    A('| 3 | R6 `CACHE_WRITE_ABUSE` | 缺 `cache_write_tokens` 与时间戳 | 跳过 | $%.4f | $0.0000 | $%.4f | 中 | 需补缓存写入量与时间戳 |' % (base, base))
    # R3
    r3_hits = []
    r3_save = 0.0
    for r in priced:
        tgt = R3_TARGET.get(r['mid'])
        if tgt and r['output_tokens'] < 1500 and r['input_tokens'] < 40000:
            ct = cost_usd(tgt, r['input_tokens'], r['output_tokens'], r['cached_tokens'], prices)
            if ct is not None:
                r3_hits.append(r)
                r3_save += max(0.0, r['cost_usd'] - ct)
    r3_save = min(r3_save, base)
    rem3 = base - r3_save
    A('| 4 | R3 `OVERPROVISIONED_MODEL` | `claude-opus-5-6` 旗舰档 + 短输出/短输入 → 目标 `claude-sonnet-5-6` 逐项重算 | %d | $%.4f | $%.4f | $%.4f | 中 | 客户是否要求旗舰档质量；实测通过率另行展示 |' %
      (len(r3_hits), base, r3_save, rem3))
    # R4
    r4 = [r for r in priced if r['任务类型'] == '批量数据清洗脚本']
    r4_base = sum(r['cost_usd'] for r in r4)
    r4_save = min(r4_base * 0.5, rem3)
    rem4 = rem3 - r4_save
    A('| 5 | R4 `NO_BATCH` | 批量数据清洗未走 Batch API（五折） | %d | $%.4f | $%.4f | $%.4f | 高 | 任务是否可离线延迟 |' %
      (len(r4), r4_base, r4_save, rem4))
    # R5 / R7
    A('| 6 | R5 `REPEAT_RETRY` | 无 request_id 且无 timestamp，跳过 | 跳过 | $%.4f | $0.0000 | $%.4f | 高 | 需补一致脱敏的请求ID或时间戳 |' % (rem4, rem4))
    A('| 7 | R7 `OUTPUT_BLOAT` | 同类样本 < 10，跳过 | 跳过 | $%.4f | $0.0000 | $%.4f | 低 | 需扩充同类样本 |' % (rem4, rem4))
    A('')
    A('### 2.1 不可计算项清单')
    A('')
    A('| 项 | 原因 | 需要补充的字段 |')
    A('|---|---|---|')
    A('| 重复重试（R5） | 无 `request_id` 与 `timestamp` | 一致脱敏的请求ID，或时间戳+模型+输入摘要+失败/空输出 |')
    A('| 缓存写入滥用（R6） | 无 `cache_write_tokens` 与会话间隔 | `cache_write_tokens`、时间戳 |')
    A('| 历史命中率目标（R2） | 无同前缀历史样本 | 同前缀请求命中率样本（≥ 10 条） |')
    A('| 输出膨胀（R7） | 每类每模型仅 2 条样本 | 同类任务 ≥ 10 条请求 |')
    if unpriced:
        A('| 未核价版本成本 | `data/pricing.json` 无已核实单价 | 官方或客户实际结算价 |')
    A('')
    A('## 3. 节省测算汇总')
    A('')
    high = r4_save
    mid_save = r4_save + r3_save
    A('| 档位 | 纳入规则 | 周期内节省额 | 月节省额（×30/D=30） | 占账单比例 |')
    A('|---|---|---:|---:|---:|')
    A('| 保守档 | 仅高置信度（R4） | $%.4f | $%.4f | %.1f%% |' % (high, high * 30, high / tot_usd * 100))
    A('| 中性档 | 高 + 中（R4+R3） | $%.4f | $%.4f | %.1f%% |' % (mid_save, mid_save * 30, mid_save / tot_usd * 100))
    A('| 乐观档 | 全部（R4+R3，R2/R7 因缺样本为 0） | $%.4f | $%.4f | %.1f%% |' % (mid_save, mid_save * 30, mid_save / tot_usd * 100))
    A('')
    A('> **重要局限**：D=1 天，×30 仅为演示折算公式；单日基准实测不可用于预测真实月度账单。所有档位附「需人工确认的业务约束」（见第 2 节末列）。')
    A('')
    A('## 4. 路由改造方案')
    A('')
    A('| 任务类型 | 当前主力模型/档位 | 建议模型/档位 | 缓存策略 | Batch 策略 | 上下文策略 | 质量风险提示 |')
    A('|---|---|---|---|---|---|---|')
    A('| 短输出轻量任务（bug 修复/审查/清洗） | `claude-opus-5-6` / medium | 先用 `claude-sonnet-5-6` / medium 做 ≥10 条同题 A/B | 稳定前缀显式断点 | 批量清洗走 Batch | 保持前缀字节级稳定 | 一次通过率不降才全量切 |')
    A('| 输出密集型任务（单测/文档） | 各 CLI 默认档 | 优先保证输出预算，不因单价降档 | 会话内复用 | 否 | 按文件切片 | 输出过短会导致返工，须单列计账 |')
    A('| 长上下文问答 | 各 CLI 默认档 | 先裁剪到 ≤ 272K 再选档 | 裁剪后缓存 | 否 | 必做 | 拆分后答案完整性抽检 |')
    A('')
    A('> 推荐对象为 `(模型版本, 推理档位, 任务类型)` 三元组；完整前沿待 S1b 全量实测产出 `output/成本-质量前沿-全量.md` 后替换。')
    A('')
    A('## 5. 30 天收益预测')
    A('')
    A('| 项目 | 数值 | 说明 |')
    A('|---|---:|---|')
    A('| 一次性改造费用 | 不适用（样例） | 真实报价见 `templates/报价单.md` |')
    A('| 预计月度节省（中性档） | $%.4f（仅公式演示） | 基于 1 天样本 ×30，不可作商务承诺 |' % (mid_save * 30))
    A('| 首月净收益 | 不适用（样例） | — |')
    A('| 回本周期 | 不适用（样例） | — |')
    A('| 后续月度维护费 | 不适用（样例） | — |')
    A('')
    A('## 6. 口径与免责')
    A('')
    A('1. 定价基线核验日期 2026-12-28，来源 `data/pricing.json`；推理档位是否影响 API 单价尚未核验，当前按同版本单价计算并注明假设。')
    A('2. S1 记录的模型为三个 CLI 当时的默认配置，非全量版本矩阵；S1b 完成后将按 `(模型版本, 推理档位)` 重写。')
    A('3. 长上下文 2×/1.5× 加价本数据集未触发；第三方中转是否同步应用以客户实际账单为准。')
    A('4. 缓存命中价按未翻倍单价近似；缓存包含口径为 `input_tokens` 包含命中量。')
    A('5. 本报告为演示样例，不含任何客户名称、API Key、邮箱、IP、原始 request_id。')
    A('')
    with open(OUT, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines))
    print('wrote', OUT, 'lines=', len(lines))
    print('tot_in=%d tot_out=%d priced=%d/%d usd=%.4f cny=%.4f r3_save=%.4f r4_save=%.4f' %
          (tot_in, tot_out, len(priced), n, tot_usd, tot_cny, r3_save, r4_save))


if __name__ == '__main__':
    main()
