#!/usr/bin/env python3
"""由 P4 前沿表生成白底浅色商务风可视化（成本 vs 质量，按版本×档位）。"""
import html
import os
import sys

W = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(W, 'scripts'))
from finalize_s2 import parse_frontier  # noqa: E402

OUT = os.path.join(W, 'output/成本-质量前沿图.html')
COLORS = {'codex': '#1f4e79', 'claude': '#2b6cb0', 'agy': '#4a7c59'}
LABELS = {'codex': 'GPT (codex)', 'claude': 'Claude', 'agy': 'Gemini (agy)'}


def main():
    rows = parse_frontier()
    priced = [r for r in rows if r['cost'] is not None]
    if not priced:
        raise RuntimeError('no priced rows')

    # 画布：白底商务风，x=官方参考成本（对数轴，避免低档挤在一起），y=均分
    W_ID, H_ID = 980, 560
    L, R, T, B = 76, 36, 56, 74
    pw, ph = W_ID - L - R, H_ID - T - B
    costs = [max(r['cost'], 1e-6) for r in priced]
    lo, hi = min(costs), max(costs)
    if hi <= lo:
        hi = lo * 2
    import math
    llo, lhi = math.log10(lo), math.log10(hi)
    llo -= 0.05
    lhi += 0.05

    def x(c):
        return L + (math.log10(max(c, 1e-6)) - llo) / (lhi - llo) * pw

    def y(score):
        return T + ph - (max(1.0, min(5.0, score)) - 1.0) / 4.0 * ph

    parts = []
    for sc in [1, 2, 3, 4, 5]:
        yy = y(sc)
        parts.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="#e3ebf4" stroke-width="1"/>'
                     % (L, yy, W_ID - R, yy))
        parts.append('<text x="%d" y="%.1f" text-anchor="end" font-size="12" fill="#5b6674">%.0f</text>'
                     % (L - 10, yy + 4, sc))
    # 质量达标区（均分 >= 4）浅色底
    parts.append('<rect x="%d" y="%.1f" width="%d" height="%.1f" fill="#eef5fc" opacity="0.7"/>'
                 % (L, T, pw, y(4) - T))
    parts.append('<text x="%d" y="%.1f" font-size="11" fill="#1f4e79">质量达标区（均分 ≥ 4）</text>'
                 % (L + 10, y(4) - 8))
    for k in range(5):
        v = 10 ** (llo + (lhi - llo) * k / 4)
        xx = x(v)
        parts.append('<line x1="%.1f" y1="%d" x2="%.1f" y2="%d" stroke="#e3ebf4" stroke-width="1"/>'
                     % (xx, T, xx, T + ph))
        parts.append('<text x="%.1f" y="%d" text-anchor="middle" font-size="11" fill="#5b6674">$%.5f</text>'
                     % (xx, T + ph + 20, v))
    parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#9db0c4" stroke-width="1.2"/>'
                 % (L, T + ph, W_ID - R, T + ph))
    parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#9db0c4" stroke-width="1.2"/>'
                 % (L, T, L, T + ph))
    for r in priced:
        xx, yy = x(r['cost']), y(r['score'])
        col = COLORS.get(r['client'], '#5b6674')
        rad = 4 + r['pass'] * 4  # 点大小表示一次通过率
        parts.append('<circle cx="%.1f" cy="%.1f" r="%.1f" fill="%s" fill-opacity="0.72" '
                     'stroke="#ffffff" stroke-width="1.2"><title>%s / %s / %s｜均分 %.2f｜一次通过 %.0f%%｜'
                     '参考成本 $%.5f｜均输入 %.0f tok</title></circle>'
                     % (xx, yy, rad, col, html.escape(r['client']), html.escape(r['version']),
                        html.escape(r['effort']), r['score'], r['pass'] * 100, r['cost'], r['in_tok']))
    parts.append('<text x="%d" y="%d" text-anchor="middle" font-size="13" fill="#1c2430">'
                 '官方参考成本（USD/次，对数轴）</text>' % (L + pw // 2, H_ID - 16))
    parts.append('<text x="20" y="%d" text-anchor="middle" font-size="13" fill="#1c2430" '
                 'transform="rotate(-90 20 %d)">质量分（1–5）</text>' % (T + ph // 2, T + ph // 2))

    legend = ''.join('<span class="lg"><i style="background:%s"></i>%s</span>' % (COLORS[k], LABELS[k])
                     for k in ['codex', 'claude', 'agy'])
    page = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>成本-质量前沿（版本 × 档位）</title><style>
body{margin:0;background:#fff;color:#1c2430;font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",Arial,sans-serif}
.wrap{max-width:1060px;margin:0 auto;padding:32px 24px 56px}
h1{font-size:26px;margin:0 0 8px;color:#1c2430}h2{font-size:18px;margin:28px 0 10px;padding-left:10px;border-left:3px solid #1f4e79;color:#1f4e79}
p{line-height:1.7;color:#5b6674;font-size:14px}.card{background:#fafcff;border:1px solid #d7e2ef;border-radius:8px;padding:18px;margin:18px 0}
.lg{display:inline-flex;align-items:center;gap:6px;margin-right:18px;font-size:13px;color:#1c2430}
.lg i{display:inline-block;width:11px;height:11px;border-radius:50%%}
table{width:100%%;border-collapse:collapse;font-size:13px}th,td{border:1px solid #d7e2ef;padding:8px 10px;text-align:left}
th{background:#e8f1fb;color:#1f4e79}tr:nth-child(even) td{background:#fafcff}
</style></head><body><div class="wrap">
<h1>成本-质量前沿（模型版本 × 推理档位）</h1>
<p>样本：%d 个已核价组合｜点大小 = 一次通过率｜浅蓝区 = 质量达标（均分 ≥ 4）｜鼠标悬停看明细。成本为短上下文官方参考价，未核价版本不进入图中。</p>
<div class="card">%s<svg viewBox="0 0 %d %d" width="100%%" style="display:block">%s</svg></div>
<h2>口径说明</h2>
<p>评分对象为（模型版本, 推理强度, 任务类型）；推理档位是否影响 API 单价尚未逐家核验，当前按同版本单价计算，中转实际结算价以客户账单为准。
CLI 启动注入的固定开销单列，不归因到模型版本或档位；轻量客观任务，不含 272K+ 长上下文与真实大型代码库。</p>
</div></body></html>""" % (len(priced), legend, W_ID, H_ID, '\n'.join(parts))
    with open(OUT, 'w', encoding='utf-8') as f:
        f.write(page)
    print('wrote', OUT, 'points=', len(priced))


if __name__ == '__main__':
    main()
