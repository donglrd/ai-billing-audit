#!/usr/bin/env python3
"""AI 账单体检确定性判定引擎（SPEC v0.2 实现）。

输入：归一化 CSV（OpenAI usage / 中转账单 / 手工汇总）
输出：可复算的异常项、三档节省汇总、客户版 Markdown 体检报告、JSON 中间结果

核心纪律：
- 扣减顺序 R5 → R1 → R2 → R6 → R3 → R4 → R7，每条在上一步剩余基数上计算，禁止重复累加；
- 未核价 / 冲突版本零估算，单列「不可计算」；
- 任何节省额均可追溯到具体输入行与公式。
"""
import argparse
import csv
import json
import math
import os
import re
import statistics
from collections import defaultdict

W = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_PRICING = os.path.join(W, 'data', 'pricing.json')
LONG_CTX = 272000
DEFAULT_FX = 7.2
RULE_ORDER = ['R5', 'R1', 'R2', 'R6', 'R3', 'R4', 'R7']
CONF = {'R5': '高', 'R1': '高', 'R2': '中', 'R6': '中', 'R3': '中', 'R4': '高', 'R7': '低'}
RULE_NAME = {
    'R5': 'REPEAT_RETRY', 'R1': 'LONG_CTX_SPIKE', 'R2': 'CACHE_LOW_HIT',
    'R6': 'CACHE_WRITE_ABUSE', 'R3': 'OVERPROVISIONED_MODEL', 'R4': 'NO_BATCH',
    'R7': 'OUTPUT_BLOAT',
}
R3_TARGET = {
    'claude-opus-5-6': 'claude-sonnet-5-6',
    'claude-opus-5-5': 'claude-sonnet-5-5',
    'claude-fable-5': 'claude-sonnet-5-5',
    'claude-fable-5-2': 'claude-sonnet-5-6',
    'gpt-6.3-astra': 'gpt-6.2-sol',
    'gpt-6.2-astra': 'gpt-6.2-sol',
    'gpt-6-astra': 'gpt-6.2-sol',
    'gpt-5.6-sol': 'gpt-5.6-terra',
    'gemini-4-neon': 'gemini-4-hydrogen',
    'gemini-4-carbon': 'gemini-4-hydrogen',
}
FLAGSHIP = {
    'claude-opus-5-6', 'claude-opus-5-5', 'claude-fable-5', 'claude-fable-5-2',
    'gpt-6.3-astra', 'gpt-6.2-astra', 'gpt-6-astra', 'gpt-5.6-sol',
    'gemini-4-neon', 'gemini-4-carbon',
}
ALIASES = {
    'timestamp': ['timestamp', 'created_at', '时间', '创建时间'],
    'model': ['model', 'model_id', '模型', '模型名称', '模型ID'],
    'effort': ['effort', '推理档位', '档位'],
    'input_tokens': ['input_tokens', 'prompt_tokens', '输入tokens', '输入', '输入tok'],
    'output_tokens': ['output_tokens', 'completion_tokens', '输出tokens', '输出', '输出tok'],
    'cached_tokens': ['cached_tokens', 'prompt_tokens_details.cached_tokens', '缓存命中', '缓存tokens', '缓存命中tok'],
    'cache_write_tokens': ['cache_write_tokens', '缓存写入', '缓存写入tok'],
    'cost': ['cost', 'total_cost', '费用', '金额'],
    'currency': ['currency', '币种'],
    'request_id': ['request_id', 'id', '请求ID', '订单号'],
    'task_type': ['task_type', '任务类型', '标签'],
    'input_summary': ['input_summary', '输入摘要'],
}


def norm_header(h):
    return (h or '').strip().lstrip('\ufeff').lower().replace(' ', '')


def to_int(v, multiplier=1):
    if v is None or str(v).strip() == '':
        return 0
    s = str(v).strip().replace(',', '')
    m = 1000 if s.upper().endswith('K') else (1000000 if s.upper().endswith('M') else multiplier)
    if s.upper().endswith(('K', 'M')):
        s = s[:-1]
    return round(float(s) * m)


def load_rows(path):
    """返回 (rows, meta)；rows 已归一化，meta 含粒度、排除行数、单位提示。"""
    with open(path, encoding='utf-8-sig', newline='') as f:
        sample = f.read(8192)
        f.seek(0)
        delim = '\t' if sample.count('\t') > sample.count(',') else ','
        reader = csv.DictReader(f, delimiter=delim)
        raw_headers = reader.fieldnames or []
        hmap = {}
        for canon, aliases in ALIASES.items():
            for a in aliases:
                for h in raw_headers:
                    nh = norm_header(h)
                    na = norm_header(a)
                    # 允许表头带单位后缀，如 输入tokens(K)、缓存命中(K)、费用(USD)
                    base_h = re.sub(r'\(k\)|\(1m\)|\(m\)|\([a-z]+\)$', '', nh)
                    if nh == na or base_h == na:
                        hmap[canon] = h
                        break
        multiplier = 1
        unit_hints = []
        for h in raw_headers:
            hl = norm_header(h)
            if '(k)' in hl or '_k' in hl or '千' in hl:
                multiplier = 1000
                unit_hints.append('表头含 K，输入/输出/缓存 token 自动 ×1000')
            elif '(1m)' in hl or '(m)' in hl:
                multiplier = 1000000
                unit_hints.append('表头含 1M，输入/输出/缓存 token 自动 ×1,000,000')
        granularity = 'request' if ('request_id' in hmap or '请求ID' in raw_headers) else 'aggregate'
        # 明细字段在表头中出现即视为可判定 request 粒度（若无 request_id 但有时间戳与逐行数据，仍标 aggregate 以保守）
        rows, excluded = [], []
        for idx, r in enumerate(reader, 2):
            if not any((v or '').strip() for v in r.values()):
                continue
            def g(k):
                return (r.get(hmap[k]) or '').strip() if k in hmap else ''
            inp = to_int(g('input_tokens'), multiplier)
            out = to_int(g('output_tokens'), multiplier)
            hit = to_int(g('cached_tokens'), multiplier)
            cw = to_int(g('cache_write_tokens'), multiplier)
            if not g('model') or inp <= 0:
                excluded.append({'line': idx, 'reason': '缺模型名或输入 tokens ≤ 0'})
                continue
            if hit < 0 or hit > inp:
                excluded.append({'line': idx, 'reason': 'cached_tokens 越界 [0, input_tokens]'})
                continue
            cost = float(g('cost')) if g('cost') else None
            cur = (g('currency') or ('USD' if 'openai' in ' '.join(raw_headers).lower() else 'CNY')).upper()
            rows.append({
                'line': idx, 'timestamp': g('timestamp'), 'model': g('model'),
                'effort': g('effort') or '未标注', 'input_tokens': inp, 'output_tokens': out,
                'cached_tokens': hit, 'cache_write_tokens': cw, 'cost': cost, 'currency': cur,
                'request_id': g('request_id'), 'task_type': g('task_type'),
                'input_summary': g('input_summary'), 'remaining': None,
            })
        meta = {
            'granularity': granularity, 'excluded': excluded, 'unit_hints': unit_hints,
            'headers': raw_headers, 'effective_rows': len(rows),
        }
        return rows, meta


def price_for(model, pricing):
    p = pricing.get(model)
    if not p or p.get('in') is None or p.get('out') is None or p.get('conf') not in ('official', 'aggregate'):
        return None
    return p


def formula_cost(row, p):
    inp, out, hit = row['input_tokens'], row['output_tokens'], row['cached_tokens']
    lc = inp > LONG_CTX
    cin = p['in'] * (2 if lc else 1)
    cout = p['out'] * (1.5 if lc else 1)
    cr = p['cache'] if p.get('cache') is not None else cin * 0.1
    h = min(1.0, max(0.0, hit / inp)) if inp else 0.0
    return (inp / 1e6) * (cin * (1 - h) + cr * h) + (out / 1e6) * cout


def classify(row):
    if row['task_type']:
        return row['task_type'], '标签'
    inp, out = row['input_tokens'], row['output_tokens']
    if inp > LONG_CTX:
        return '长上下文问答', '推断'
    if out > 15000:
        return '多步 Agent 任务', '推断'
    if out < 1500 and inp < 40000:
        return '单文件修复 / 代码审查', '推断'
    return '其他', '推断'


def run_rules(rows, meta, pricing, fx=DEFAULT_FX, currency='USD'):
    """执行 R5→R1→R2→R6→R3→R4→R7，返回完整可复算结果。"""
    granularity = meta['granularity']
    unpriced_rows = []
    priced_rows = []
    for r in rows:
        r['category'], r['category_src'] = classify(r)
        p = price_for(r['model'], pricing)
        if p is None:
            unpriced_rows.append(r)
            r['remaining'] = 0.0
            r['base_cost'] = 0.0
            r['priced'] = False
        else:
            r['price'] = p
            r['base_cost'] = formula_cost(r, p)
            r['remaining'] = r['base_cost']
            r['priced'] = True
            priced_rows.append(r)

    D = None
    ts = [r['timestamp'] for r in rows if r['timestamp']]
    if len(ts) >= 2:
        try:
            from datetime import datetime
            ds = [datetime.fromisoformat(t.replace('Z', '+00:00')) for t in ts]
            D = (max(ds) - min(ds)).days or 1
        except Exception:
            D = None
    month_factor = 30 / D if D else None
    total_in = sum(r['input_tokens'] for r in rows)
    total_in_month = total_in * month_factor if month_factor else total_in * 30

    findings = {k: {'rule': k, 'name': RULE_NAME[k], 'conf': CONF[k],
                    'hits': 0, 'base': 0.0, 'saving': 0.0, 'remaining': 0.0,
                    'constraints': '', 'details': []} for k in RULE_ORDER}
    unknowns = []

    # R5: 重复重试（保留首次，其余在剩余基数中全额扣除）
    if granularity == 'request':
        seen = {}
        for r in priced_rows:
            rid = r['request_id'] or ('' if not r['timestamp'] else
                                      (r['timestamp'], r['model'], r['input_summary']))
            if not rid:
                continue
            if rid in seen:
                f = findings['R5']
                cut = min(r['remaining'], r['base_cost'])
                f['hits'] += 1
                f['base'] += cut
                f['saving'] += cut
                r['remaining'] -= cut
                f['details'].append({'line': r['line'], 'model': r['model'], 'saving': round(cut, 6)})
            else:
                seen[rid] = r
        findings['R5']['constraints'] = '是否属于业务必要重试'
    else:
        unknowns.append(('重复重试（R5）', '聚合粒度，无逐请求标识', '一致脱敏的请求ID或时间戳+模型+输入摘要'))

    # R1: 超 272K 拆分
    if granularity == 'request':
        for r in priced_rows:
            if r['input_tokens'] <= LONG_CTX or r['remaining'] <= 0:
                continue
            n = math.ceil(r['input_tokens'] / LONG_CTX)
            part = r['input_tokens'] / n
            if n < 2 or part > LONG_CTX:
                continue
            p = r['price']
            h = r['cached_tokens'] / r['input_tokens']
            cin = p['in'] * (2 if part > LONG_CTX else 1)
            cout = p['out'] * (1.5 if part > LONG_CTX else 1)
            cr = p['cache'] if p.get('cache') is not None else cin * 0.1
            one = (part / 1e6) * (cin * (1 - h) + cr * h) + (r['output_tokens'] / n / 1e6) * cout
            saved = max(0.0, r['remaining'] - n * one)
            if saved > 0:
                f = findings['R1']
                f['hits'] += 1; f['base'] += r['remaining']; f['saving'] += saved
                r['remaining'] -= saved
                f['details'].append({'line': r['line'], 'model': r['model'], 'n': n, 'saving': round(saved, 6)})
        findings['R1']['constraints'] = '会话语义是否允许拆分'
    else:
        unknowns.append(('长上下文加价（R1）', '聚合粒度，无法判定单次输入是否 >272K', '逐请求明细'))

    # R2: 低缓存命中（无同前缀历史样本时 h*=0，仅提示）
    if granularity == 'request' and total_in_month >= 5_000_000:
        low = [r for r in priced_rows if r['cached_tokens'] / r['input_tokens'] < 0.2]
        findings['R2']['hits'] = len(low)
        findings['R2']['base'] = sum(r['remaining'] for r in low)
        findings['R2']['constraints'] = '是否存在稳定前缀可缓存；h* 须由同前缀历史样本 P90 实测后代入'
        unknowns.append(('缓存命中目标（R2 节省额）', '缺同前缀历史命中率样本，h*=0，仅提示不计节省', '同前缀请求命中率样本（≥10 条）'))
    else:
        unknowns.append(('缓存低命中（R2）', '月输入 <5M 或聚合粒度', '逐请求明细与月度累计输入'))

    # R6: 缓存写入滥用
    if granularity == 'request':
        cw_rows = [r for r in priced_rows if r['cache_write_tokens'] > 0 and r['timestamp']]
        if not cw_rows:
            unknowns.append(('缓存写入滥用（R6）', '缺 cache_write_tokens 或时间戳', '缓存写入 tokens 与会话时间戳'))
        findings['R6']['constraints'] = '是否需要 12h 长有效期'
    else:
        unknowns.append(('缓存写入滥用（R6）', '聚合粒度', '逐请求缓存写入量与时间戳'))

    # R3: 旗舰档降档（固定目标档逐项重算，不乘质量通过率）
    if granularity == 'request':
        for r in priced_rows:
            if (r['model'] not in FLAGSHIP or r['output_tokens'] >= 1500
                    or r['input_tokens'] >= 40000 or r['remaining'] <= 0):
                continue
            tgt = R3_TARGET.get(r['model'])
            pt = price_for(tgt, pricing) if tgt else None
            if not pt:
                continue
            ct = formula_cost(r, pt)
            saved = min(r['remaining'], max(0.0, r['base_cost'] - ct))
            if saved > 0:
                f = findings['R3']
                f['hits'] += 1; f['base'] += r['remaining']; f['saving'] += saved
                r['remaining'] -= saved
                f['details'].append({'line': r['line'], 'model': r['model'], 'target': tgt, 'saving': round(saved, 6)})
        findings['R3']['constraints'] = '客户是否要求旗舰档质量；须先做 ≥10 条同题 A/B'

    # R4: 未走 Batch（批量数据清洗五折）
    if granularity == 'request':
        for r in priced_rows:
            if '批量数据清洗' not in r['category'] or r['remaining'] <= 0:
                continue
            saved = r['remaining'] * 0.5
            f = findings['R4']
            f['hits'] += 1; f['base'] += r['remaining']; f['saving'] += saved
            r['remaining'] -= saved
            f['details'].append({'line': r['line'], 'model': r['model'], 'saving': round(saved, 6)})
        findings['R4']['constraints'] = '任务是否可离线延迟'

    # R7: 输出膨胀（同类任务 P90，样本 ≥10）
    by_cat = defaultdict(list)
    for r in priced_rows:
        by_cat[r['category']].append(r['output_tokens'])
    p90 = {c: sorted(v)[min(len(v) - 1, math.ceil(0.9 * len(v)) - 1)]
           for c, v in by_cat.items() if len(v) >= 10 and statistics.median(v) > 0}
    for r in priced_rows:
        c = r['category']
        if c not in p90 or r['output_tokens'] <= p90[c] or r['remaining'] <= 0:
            continue
        saved = min(r['remaining'], (r['output_tokens'] - p90[c]) / 1e6 * r['price']['out'])
        if saved > 0:
            f = findings['R7']
            f['hits'] += 1; f['base'] += r['remaining']; f['saving'] += saved
            r['remaining'] -= saved
            f['details'].append({'line': r['line'], 'model': r['model'], 'p90': p90[c], 'saving': round(saved, 6)})
    if not p90:
        unknowns.append(('输出膨胀（R7）', '同类任务样本 <10 或中位数为 0', '同类任务 ≥10 条请求'))

    if unpriced_rows:
        unknowns.append(('未核价版本成本', '%d 行在 data/pricing.json 无已核实单价，零估算' % len(unpriced_rows),
                         '官方或客户实际结算价'))
    for k in RULE_ORDER:
        findings[k]['remaining'] = findings[k]['base'] - findings[k]['saving']

    total_base = sum(r['base_cost'] for r in priced_rows)
    total_remaining = sum(r['remaining'] for r in priced_rows)
    # 三档：保守=高(R5/R1/R4)，中性=高+中(+R2/R6/R3)，乐观=全部(+R7)
    tiers = {}
    for name, keys in [('保守档', ['R5', 'R1', 'R4']),
                       ('中性档', ['R5', 'R1', 'R4', 'R2', 'R6', 'R3']),
                       ('乐观档', RULE_ORDER)]:
        s = sum(findings[k]['saving'] for k in keys)
        tiers[name] = {'rules': keys, 'period_saving': s,
                       'monthly_saving': s * month_factor if month_factor else None,
                       'pct': s / total_base * 100 if total_base else 0}

    return {
        'granularity': granularity, 'period_days': D, 'month_factor': month_factor,
        'total_in': total_in, 'total_out': sum(r['output_tokens'] for r in rows),
        'total_hit': sum(r['cached_tokens'] for r in rows),
        'total_base': total_base, 'total_remaining': total_remaining,
        'effective_rows': len(rows), 'unpriced_rows': len(unpriced_rows),
        'findings': findings, 'tiers': tiers, 'unknowns': unknowns,
        'fx': fx, 'currency': currency, 'rows': rows,
    }


def render_md(res, title='AI 账单体检报告'):
    L = []
    A = L.append
    A('# %s' % title)
    A('')
    A('| 项目 | 内容 |')
    A('|---|---|')
    A('| 数据粒度 | `%s` |' % res['granularity'])
    A('| 账单跨度 D | %s 天 |' % (res['period_days'] if res['period_days'] else '未知（未折算）'))
    A('| 月折算系数 | %s |' % (('×30/%d = %.4f' % (res['period_days'], res['month_factor'])) if res['month_factor'] else '未折算'))
    A('| 有效行数 / 未核价行数 | %d / %d |' % (res['effective_rows'], res['unpriced_rows']))
    A('| 总输入 / 缓存命中 / 总输出 tok | %s / %s / %s |' %
      (format(res['total_in'], ','), format(res['total_hit'], ','), format(res['total_out'], ',')))
    A('| 复算基线费用（USD） | $%.4f |' % res['total_base'])
    A('')
    A('## 异常项清单（扣减顺序 R5 → R1 → R2 → R6 → R3 → R4 → R7）')
    A('')
    A('| 顺序 | 规则 | 置信度 | 命中行数 | 基数($) | 节省额($) | 剩余基数($) | 需人工确认的业务约束 |')
    A('|---:|---|---|---:|---:|---:|---:|---|')
    for i, k in enumerate(RULE_ORDER, 1):
        f = res['findings'][k]
        A('| %d | %s `%s` | %s | %d | %.4f | %.4f | %.4f | %s |' %
          (i, f['name'], k, f['conf'], f['hits'], f['base'], f['saving'], f['remaining'], f['constraints']))
    A('')
    A('## 节省测算汇总')
    A('')
    A('| 档位 | 纳入规则 | 周期内节省($) | 月节省($) | 占基线比例 |')
    A('|---|---|---:|---:|---:|')
    for name, t in res['tiers'].items():
        m = ('$%.4f' % t['monthly_saving']) if t['monthly_saving'] is not None else '未折算'
        A('| %s | %s | $%.4f | %s | %.1f%% |' % (name, '+'.join(t['rules']), t['period_saving'], m, t['pct']))
    A('')
    A('## 不可计算项清单')
    A('')
    A('| 项 | 原因 | 需要补充的字段 |')
    A('|---|---|---|')
    for item in res['unknowns']:
        A('| %s | %s | %s |' % item)
    A('')
    A('## 口径与免责')
    A('')
    A('1. 定价基线核验日期见 `data/pricing.json`；未核价 / 冲突版本零估算。')
    A('2. SPEC v0.2 公式复算；长上下文缓存命中价按未翻倍单价近似；推理档位是否影响单价按同版本单价假设。')
    A('3. 降档建议须先做 ≥10 条同题 A/B 验证，一次通过率不降才全量切换。')
    A('4. 本报告不含客户名称、API Key、邮箱、IP、原始 request_id。')
    return '\n'.join(L) + '\n'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('csv', nargs='?', help='输入 CSV/TSV 路径')
    ap.add_argument('--pricing', default=DEFAULT_PRICING)
    ap.add_argument('--out-md', default='')
    ap.add_argument('--out-json', default='')
    ap.add_argument('--fx', type=float, default=DEFAULT_FX)
    a = ap.parse_args()
    if not a.csv:
        ap.error('需要输入 CSV 路径')
    pricing = json.load(open(a.pricing, encoding='utf-8'))['prices']
    rows, meta = load_rows(a.csv)
    res = run_rules(rows, meta, pricing, fx=a.fx)
    if a.out_md:
        open(a.out_md, 'w', encoding='utf-8').write(render_md(res))
        print('WROTE', a.out_md)
    if a.out_json:
        slim = {k: v for k, v in res.items() if k != 'rows'}
        slim['excluded'] = meta['excluded']
        slim['unit_hints'] = meta['unit_hints']
        json.dump(slim, open(a.out_json, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
        print('WROTE', a.out_json)
    print('rows=%d granularity=%s base=%.4f conservative=%.4f moderate=%.4f optimistic=%.4f' %
          (res['effective_rows'], res['granularity'], res['total_base'],
           res['tiers']['保守档']['period_saving'], res['tiers']['中性档']['period_saving'],
           res['tiers']['乐观档']['period_saving']))
    for k in RULE_ORDER:
        f = res['findings'][k]
        if f['saving'] > 0:
            print('  %s %s hits=%d saving=%.4f' % (k, f['name'], f['hits'], f['saving']))


if __name__ == '__main__':
    main()
