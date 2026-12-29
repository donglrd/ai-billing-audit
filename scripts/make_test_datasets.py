#!/usr/bin/env python3
"""生成 S5 引擎验收所需的 3 份数据集（1 份真实实测 + 2 份明确标注的合成测试数据）。"""
import csv
import os

W = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
D = os.path.join(W, 'data', 'datasets')
os.makedirs(D, exist_ok=True)

MAP = {
    'gpt(codex)': ('gpt-6.1-terra', 'medium'),
    'claude': ('claude-opus-5-6', 'medium'),
    'gemini(agy)': ('gemini-4-carbon', 'default'),
}


def ds1():
    """真实数据：S1 48 条 CLI 实测映射为当时默认模型 ID。"""
    src = os.path.join(W, 'data', 'tasks.csv')
    rows = list(csv.DictReader(open(src, encoding='utf-8')))
    out = os.path.join(D, 'dataset_s1_real.csv')
    fields = ['时间', '模型', '推理档位', '输入tokens', '输出tokens', '缓存命中', '任务类型', '备注']
    with open(out, 'w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for r in rows:
            mid, eff = MAP[r['模型']]
            w.writerow({
                '时间': '2026-12-28T10:00:00Z', '模型': mid, '推理档位': eff,
                '输入tokens': r['输入tok'], '输出tokens': r['输出tok'],
                '缓存命中': round(int(r['输入tok']) * float(r['缓存命中%']) / 100),
                '任务类型': r['任务类型'], '备注': 'S1真实实测 | ' + r['备注'],
            })
    print('wrote', out, len(rows))


def ds2():
    """合成边界测试数据：覆盖 R5/R1/R3/R4/R2/R7 与未核价版本。"""
    out = os.path.join(D, 'dataset_synth_edge.csv')
    fields = ['timestamp', 'request_id', 'model', 'effort', 'input_tokens',
              'output_tokens', 'cached_tokens', 'cache_write_tokens', 'cost', 'currency', 'task_type']
    rows = [
        # R5 重复重试：同一 id 出现 2 次
        ('2026-12-01T10:00:00Z', 'R001', 'gpt-6.2-sol', 'medium', 100000, 2000, 0, 0, 0.24, 'USD', '单文件 bug 修复'),
        ('2026-12-01T10:00:01Z', 'R001', 'gpt-6.2-sol', 'medium', 100000, 2000, 0, 0, 0.24, 'USD', '单文件 bug 修复'),
        # R1 超 272K：300K 输入，触发输入×2、输出×1.5
        ('2026-12-01T10:05:00Z', 'R002', 'gpt-6.2-sol', 'medium', 300000, 3000, 0, 0, 1.65, 'USD', '长上下文问答'),
        # R3 旗舰档短输出
        ('2026-12-01T10:10:00Z', 'R003', 'claude-opus-5-6', 'high', 20000, 500, 0, 0, 0.09, 'USD', '代码审查'),
        # R4 批量数据清洗（应走 Batch 五折）
        ('2026-12-01T10:15:00Z', 'R004', 'gpt-6.2-sol', 'low', 100000, 1000, 0, 0, 0.21, 'USD', '批量数据清洗'),
        # 未核价版本：零估算
        ('2026-12-01T10:20:00Z', 'R005', 'claude-haiku-5-5', 'medium', 50000, 1000, 0, 0, 0.05, 'USD', '单文件 bug 修复'),
        # 低缓存命中（R2 提示，无同前缀历史样本 → h*=0）
        ('2026-12-01T10:25:00Z', 'R006', 'gpt-6.2-sol', 'medium', 100000, 1000, 1000, 0, 0.2081, 'USD', '代码审查'),
    ]
    # 补足 12 条同任务样本以触发 R7（P90）
    for i in range(12):
        rows.append(('2026-12-01T11:%02d:00Z' % i, 'R1%02d' % i, 'gpt-6.2-sol', 'medium',
                     10000, 800, 0, 0, 0.0224, 'USD', '方案与文档'))
    rows.append(('2026-12-02T11:00:00Z', 'R199', 'gpt-6.2-sol', 'medium',
                 10000, 9000, 0, 0, 0.11, 'USD', '方案与文档'))
    with open(out, 'w', encoding='utf-8', newline='') as f:
        w = csv.writer(f)
        w.writerow(fields)
        w.writerows(rows)
    print('wrote', out, len(rows), '(SYNTHETIC TEST DATA)')


def ds3():
    """合成聚合汇总：只有聚合行，验证低置信度通道与单位 (K) 换算。"""
    out = os.path.join(D, 'dataset_synth_aggregate.csv')
    fields = ['模型', '输入tokens(K)', '输出tokens(K)', '缓存命中(K)', '费用(USD)']
    rows = [
        ('gpt-6.2-sol', 2500, 300, 500, 5.05),
        ('claude-opus-5-6', 800, 120, 0, 3.84),
        ('claude-haiku-5-5', 400, 60, 0, 0.40),
    ]
    with open(out, 'w', encoding='utf-8', newline='') as f:
        w = csv.writer(f)
        w.writerow(fields)
        w.writerows(rows)
    print('wrote', out, len(rows), '(SYNTHETIC TEST DATA)')


if __name__ == '__main__':
    ds1(); ds2(); ds3()
