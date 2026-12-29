#!/usr/bin/env python3
"""S5 引擎验收：3 份数据集跑通 + 独立手算校验（误差 <5%）+ 扣减守恒 + 隐私检查。"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import audit_engine as ae

W = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
D = os.path.join(W, 'data', 'datasets')
PRICING = json.load(open(os.path.join(W, 'data', 'pricing.json'), encoding='utf-8'))['prices']
OUT = os.path.join(W, 'output')


def check(name, cond, detail=''):
    print(('PASS ' if cond else 'FAIL ') + name + ((' | ' + detail) if detail else ''))
    if not cond:
        raise SystemExit(1)


def main():
    files = [
        ('dataset_s1_real.csv', 'S1 真实实测 48 条'),
        ('dataset_synth_edge.csv', '合成边界用例（R1/R3/R4/R5/R7/未核价）'),
        ('dataset_synth_aggregate.csv', '合成聚合汇总（低置信度通道 + K 单位）'),
    ]
    for fn, desc in files:
        path = os.path.join(D, fn)
        rows, meta = ae.load_rows(path)
        res = ae.run_rules(rows, meta, PRICING)
        md = ae.render_md(res, 'AI 账单体检报告 · ' + desc)
        out_md = os.path.join(OUT, '引擎验收-' + fn.replace('.csv', '.md'))
        open(out_md, 'w', encoding='utf-8').write(md)
        # 扣减守恒：每步 基数 - 节省额 == 剩余基数
        for k, f in res['findings'].items():
            assert abs((f['base'] - f['saving']) - f['remaining']) < 1e-6, (fn, k)
        # 总节省 ≤ 总基线，且剩余 = 基线 - 总节省
        tot_save = sum(f['saving'] for f in res['findings'].values())
        assert tot_save <= res['total_base'] + 1e-6, (fn, 'over-deduction')
        assert abs(res['total_remaining'] - (res['total_base'] - tot_save)) < 1e-6, (fn, 'conservation')
        # 隐私：输出不含 request_id 原值、邮箱、Key
        for bad in ['R001', 'R002', 'R003', 'sk-', '@qq.com']:
            assert bad not in md, (fn, 'privacy leak ' + bad)
        print('--- %s ---' % desc)
        print('  rows=%d granularity=%s base=%.4f saving=%.4f tiers=%s' %
              (res['effective_rows'], res['granularity'], res['total_base'], tot_save,
               {k: round(v['period_saving'], 4) for k, v in res['tiers'].items()}))
        print('  ->', out_md)

    # 独立手算校验：R1 拆分公式与带 cost 字段偏差 <5%
    rows, meta = ae.load_rows(os.path.join(D, 'dataset_synth_edge.csv'))
    res = ae.run_rules(rows, meta, PRICING)
    p62 = PRICING['gpt-6.2-sol']
    # 300K 输入触发输入×2($4)、输出×1.5($15)；拆为 2 次 150K/1500 后回到标准价 $2/$10
    expected_r1 = (300000 / 1e6 * 4 + 3000 / 1e6 * 15) - (150000 / 1e6 * 2 + 1500 / 1e6 * 10) * 2
    got_r1 = res['findings']['R1']['saving']
    err = abs(got_r1 - expected_r1) / expected_r1 * 100
    check('R1 独立手算误差 < 5%%', err < 5, 'expected=%.4f got=%.4f err=%.2f%%' % (expected_r1, got_r1, err))
    # R5 重复重试：保留首次，扣除第二次全部成本
    expected_r5 = 100000 / 1e6 * 2 + 2000 / 1e6 * 10
    err5 = abs(res['findings']['R5']['saving'] - expected_r5) / expected_r5 * 100
    check('R5 独立手算误差 < 5%%', err5 < 5, 'expected=%.4f got=%.4f' %
          (expected_r5, res['findings']['R5']['saving']))
    # R4 Batch 五折：单条批量清洗基数的一半
    expected_r4 = (100000 / 1e6 * 2 + 1000 / 1e6 * 10) * 0.5
    err4 = abs(res['findings']['R4']['saving'] - expected_r4) / expected_r4 * 100
    check('R4 独立手算误差 < 5%%', err4 < 5, 'expected=%.4f got=%.4f' %
          (expected_r4, res['findings']['R4']['saving']))
    # 账单自带 cost 与公式偏差校验（合成数据首行 100K/2K 应为 $0.22，账单填 $0.24 → 9.1% 口径不符）
    row0 = rows[0]
    formula = ae.formula_cost(row0, p62)
    dev = abs(row0['cost'] - formula) / formula * 100
    check('账单 cost 偏差检测（>5% 应标记）', dev > 5, 'formula=%.4f bill=%.4f dev=%.1f%%' % (formula, row0['cost'], dev))
    # K 单位换算
    aggs, ameta = ae.load_rows(os.path.join(D, 'dataset_synth_aggregate.csv'))
    check('聚合 K 单位换算正确', aggs[0]['input_tokens'] == 2500000 and aggs[0]['cached_tokens'] == 500000,
          'in=%d hit=%d' % (aggs[0]['input_tokens'], aggs[0]['cached_tokens']))
    ares = ae.run_rules(aggs, ameta, PRICING)
    check('聚合粒度不套单次阈值规则', ameta['granularity'] == 'aggregate' and
          all(ares['findings'][k]['saving'] == 0 for k in ['R1', 'R3', 'R4', 'R5', 'R6', 'R7']))
    print('ALL CHECKS PASSED')


if __name__ == '__main__':
    main()
