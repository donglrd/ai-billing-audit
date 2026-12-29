#!/usr/bin/env python3
"""把工作区 Markdown 文档转为白底浅色商务风静态 HTML（无外部依赖）。

支持：标题、表格、无序/有序列表、代码块、引用、粗体、行内代码、水平线、普通段落。
"""
import html
import os
import re
import sys

CSS = """
:root{--bg:#ffffff;--soft:#f4f7fb;--blue-soft:#e8f1fb;--line:#d7e2ef;
--ink:#1c2430;--muted:#5b6674;--primary:#1f4e79;--accent:#2b6cb0;--warn:#8a5a00;--warn-bg:#fdf5e6}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);
font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei","Helvetica Neue",Arial,sans-serif;
line-height:1.7;font-size:15px}.wrap{max-width:960px;margin:0 auto;padding:32px 24px 64px}
h1{font-size:30px;line-height:1.3;margin:0 0 14px;color:var(--ink);font-weight:700}
h2{font-size:21px;margin:34px 0 12px;padding-left:12px;border-left:3px solid var(--primary)}
h3{font-size:17px;margin:24px 0 8px;color:var(--primary)}
p{margin:0 0 12px}table{width:100%;border-collapse:collapse;margin:14px 0}
th,td{border:1px solid var(--line);padding:9px 12px;text-align:left;vertical-align:top;font-size:14px}
th{background:var(--blue-soft);color:var(--primary);font-weight:600}
tr:nth-child(even) td{background:#fafcff}
ul,ol{margin:8px 0 12px;padding-left:24px}li{margin-bottom:6px}
blockquote{margin:14px 0;padding:10px 16px;background:var(--warn-bg);border-left:3px solid #d6b26b;color:var(--warn);font-size:14px}
blockquote p{margin:0 0 6px}blockquote p:last-child{margin:0}
code{background:var(--soft);border:1px solid var(--line);padding:1px 5px;border-radius:3px;font-size:13px}
pre{background:var(--soft);border:1px solid var(--line);border-radius:6px;padding:14px 16px;overflow-x:auto}
pre code{background:none;border:none;padding:0}
hr{border:none;border-top:1px solid var(--line);margin:28px 0}
a{color:var(--accent);text-decoration:none}a:hover{text-decoration:underline}
strong{color:var(--ink)}
@media(max-width:680px){.wrap{padding:20px 16px 48px}h1{font-size:24px}table{font-size:12px}}
@media print{.wrap{max-width:none}}
"""


def inline(s):
    s = html.escape(s)
    s = re.sub(r'`([^`]+)`', r'<code>\1</code>', s)
    s = re.sub(r'\*\*([^*]+)\*\*', r'<strong>\1</strong>', s)
    return s


def convert(md, title=None):
    lines = md.splitlines()
    out = []
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            i += 1
            continue
        if stripped.startswith('```'):
            lang = stripped[3:].strip()
            buf = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith('```'):
                buf.append(html.escape(lines[i]))
                i += 1
            i += 1
            out.append('<pre><code class="%s">%s</code></pre>' % (html.escape(lang), '\n'.join(buf)))
            continue
        if stripped.startswith('|') and i + 1 < len(lines) and re.match(r'^\|[\s:|\-]+\|$', lines[i + 1].strip()):
            header = [c.strip() for c in stripped.strip('|').split('|')]
            i += 2
            rows = []
            while i < len(lines) and lines[i].strip().startswith('|'):
                rows.append([c.strip() for c in lines[i].strip().strip('|').split('|')])
                i += 1
            th = ''.join('<th>%s</th>' % inline(c) for c in header)
            body = ''.join('<tr>' + ''.join('<td>%s</td>' % inline(c) for c in r) + '</tr>' for r in rows)
            out.append('<table><thead><tr>%s</tr></thead><tbody>%s</tbody></table>' % (th, body))
            continue
        m = re.match(r'^(#{1,6})\s+(.*)$', stripped)
        if m:
            lvl = min(6, len(m.group(1)) + 1)  # md # -> html h2 (页面已有 h1 标题)
            out.append('<h%d>%s</h%d>' % (lvl, inline(m.group(2)), lvl))
            i += 1
            continue
        if stripped.startswith('> '):
            buf = []
            while i < len(lines) and lines[i].strip().startswith('> '):
                buf.append('<p>%s</p>' % inline(lines[i].strip()[2:]))
                i += 1
            out.append('<blockquote>%s</blockquote>' % ''.join(buf))
            continue
        if re.match(r'^[-*]\s+', stripped):
            buf = []
            while i < len(lines) and re.match(r'^[-*]\s+', lines[i].strip()):
                buf.append('<li>%s</li>' % inline(re.sub(r'^[-*]\s+', '', lines[i].strip())))
                i += 1
            out.append('<ul>%s</ul>' % ''.join(buf))
            continue
        if re.match(r'^\d+\.\s+', stripped):
            buf = []
            while i < len(lines) and re.match(r'^\d+\.\s+', lines[i].strip()):
                buf.append('<li>%s</li>' % inline(re.sub(r'^\d+\.\s+', '', lines[i].strip())))
                i += 1
            out.append('<ol>%s</ol>' % ''.join(buf))
            continue
        if stripped == '---':
            out.append('<hr>')
            i += 1
            continue
        buf = []
        while i < len(lines) and lines[i].strip() and not (
            lines[i].strip().startswith('```') or lines[i].strip().startswith('|')
            or lines[i].strip().startswith('> ') or re.match(r'^#{1,6}\s+', lines[i].strip())
            or re.match(r'^[-*]\s+', lines[i].strip()) or re.match(r'^\d+\.\s+', lines[i].strip())
            or lines[i].strip() == '---'
        ):
            buf.append(inline(lines[i].strip()))
            i += 1
        out.append('<p>%s</p>' % ' '.join(buf))
    title = title or '文档'
    return ('<!DOCTYPE html>\n<html lang="zh-CN"><head><meta charset="UTF-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>%s</title><style>%s</style></head><body><div class="wrap">'
            '<h1>%s</h1>\n%s\n</div></body></html>\n' % (html.escape(title), CSS, html.escape(title), '\n'.join(out)))


def main():
    W = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    O = os.path.join(W, 'output')
    pairs = [
        ('账单提交清单.md', '账单提交清单.html', '账单提交清单'),
        ('对照表-公开版.md', '对照表-公开版.html', '常用任务成本-质量对照表（公开版）'),
        ('分层实测摘要.md', '分层实测摘要.html', '分层实测摘要（模型版本 × 推理档位）'),
    ]
    for src, dst, title in pairs:
        if not os.path.exists(os.path.join(O, src)):
            continue
        md = open(os.path.join(O, src), encoding='utf-8').read()
        open(os.path.join(O, dst), 'w', encoding='utf-8').write(convert(md, title))
        print('wrote', os.path.join(O, dst))


if __name__ == '__main__':
    main()
