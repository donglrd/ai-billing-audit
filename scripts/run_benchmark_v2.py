#!/usr/bin/env python3
"""S1b 全量分层基准采集器：(客户端 × 模型版本 × 推理档位) × 8 类任务 × N 轮。

支持断点续跑、按客户端分片、逐条落盘；不读全局配置，不编造任何数据。
"""
import argparse
import concurrent.futures
import csv
import json
import os
import subprocess
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import run_benchmark as _rb
from run_benchmark import TASKS, grade, parse_usage  # 复用 S1 已验证的客观判分与用量解析

# 沙箱 broker 记录上限修复：S1 的 run_python 每次判分都创建/删除临时目录，
# 高并发下会迅速耗尽会话级 broker 配额(8192)。此处覆盖为不创建任何目录的执行器。
def _run_python_no_tmpdir(code, timeout=6):
    try:
        r = subprocess.run([sys.executable, '-I', '-c', code],
                           capture_output=True, text=True, timeout=timeout,
                           cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        return r.returncode == 0, (r.stdout + r.stderr).strip()[:300]
    except subprocess.TimeoutExpired:
        return False, 'TIMEOUT'
    except Exception as e:
        return False, repr(e)

_rb.run_python = _run_python_no_tmpdir

W = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CATALOG = os.path.join(W, 'data/model_catalog.json')
PROBE = os.path.join(W, 'data/probe_results.jsonl')
JSONL = os.path.join(W, 'data/tasks_v2.jsonl')
FAIL_PATH = os.path.join(W, 'data/tasks_v2_failures.jsonl')
CSV_PATH = os.path.join(W, 'data/tasks_v2.csv')
FIELDS = ['日期', '客户端', '模型版本', '推理档位', '模型ID', '任务类型',
          '输入tok', '输出tok', '缓存命中%', '缓存写入tok', '耗时s',
          '一次通过', '返工次数', '质量分1-5', '判定明细', '轮次', '状态']


def load_combos(client_filter='all', only_supported=True):
    cat = json.load(open(CATALOG, encoding='utf-8'))
    combos = []
    for v in cat['versions']:
        for model in v['models']:
            for effort in v['efforts']:
                combos.append({'client': v['client'], 'version': model,
                               'effort': effort, 'model_id': model})
    for c in cat['agy']['combinations']:
        combos.append({'client': 'agy', 'version': c['version'],
                       'effort': c['effort'], 'model_id': c['model_id']})
    if client_filter != 'all':
        combos = [c for c in combos if c['client'] == client_filter]
    if only_supported and os.path.exists(PROBE):
        supported = set()
        for line in open(PROBE, encoding='utf-8'):
            try:
                d = json.loads(line)
                if d.get('status') == 'supported':
                    supported.add((d['client'], d['model_id'], d['effort']))
            except Exception:
                pass
        if supported:
            combos = [c for c in combos if (c['client'], c['model_id'], c['effort']) in supported]
    return combos


def build_cmd(c, prompt):
    if c['client'] == 'codex':
        return (['codex', 'exec', '--skip-git-repo-check', '--json',
                 '-m', c['model_id'], '-c', 'model_reasoning_effort=' + c['effort']], prompt)
    if c['client'] == 'claude':
        return (['claude', '-p', prompt, '--output-format', 'json',
                 '--model', c['model_id'], '--effort', c['effort']], None)
    if c['client'] == 'agy':
        return (['agy', '-p', prompt, '--output-format', 'json',
                 '--model', c['model_id'], '--effort', c['effort']], None)
    raise ValueError(c['client'])


def key(c, task, rnd):
    return '|'.join([c['client'], c['model_id'], c['effort'], task['id'], str(rnd)])


def load_done(paths=None):
    done = set()
    for p in (paths or [JSONL]):
        if os.path.exists(p):
            for line in open(p, encoding='utf-8'):
                try:
                    d = json.loads(line)
                    done.add(d['key'])
                except Exception:
                    pass
    return done


def call(c, prompt):
    """失败自动退避重试 3 次（网关限流/瞬时空响应）；仍失败则交上层记入失败日志。"""
    cmd, inp = build_cmd(c, prompt)
    last = None
    for attempt in range(3):
        t = time.time()
        try:
            r = subprocess.run(cmd, input=inp, capture_output=True, text=True,
                               timeout=180, cwd=W)
            sec = round(time.time() - t, 1)
            text, usage = parse_usage('gpt(codex)' if c['client'] == 'codex' else 'other', r.stdout)
            if not text:
                text = r.stdout.strip()[-600:]
            res = {'rc': r.returncode, 'sec': sec, 'text': text, 'usage': usage,
                   'stderr_tail': r.stderr.strip()[-300:]}
        except subprocess.TimeoutExpired:
            res = {'rc': -1, 'sec': round(time.time() - t, 1), 'text': '',
                   'usage': {'input_tokens': 0, 'output_tokens': 0,
                             'cached_tokens': 0, 'cache_write_tokens': 0},
                   'stderr_tail': 'TIMEOUT'}
        if res['rc'] == 0 and res['text']:
            return res
        last = res
        if attempt < 2:
            time.sleep(3 * (attempt + 1))
    return last


def export_csv(path=CSV_PATH):
    import glob
    files = [fp for fp in sorted(glob.glob(os.path.join(W, 'data', 'tasks_v2*.jsonl')))
             if not fp.endswith('failures.jsonl')]
    seen = set()
    rows = []
    for fp in files:
        for l in open(fp, encoding='utf-8'):
            if not l.strip():
                continue
            try:
                d = json.loads(l)
            except Exception:
                continue
            if d['key'] in seen:
                continue
            seen.add(d['key'])
            rows.append(d['row'])
    with open(path, 'w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction='ignore')
        w.writeheader()
        for r in rows:
            w.writerow(r)
    return len(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--workers', type=int, default=2)
    ap.add_argument('--rounds', type=int, default=2)
    ap.add_argument('--client', default='all', choices=['all', 'codex', 'claude', 'agy'])
    ap.add_argument('--all-combos', action='store_true', help='忽略 P1 探测结果，用目录全量')
    ap.add_argument('--limit', type=int, default=0, help='最多执行多少次调用（0=不限，调试用）')
    ap.add_argument('--csv-name', default='tasks_v2.csv', help='导出 CSV 文件名')
    ap.add_argument('--jsonl-name', default='tasks_v2.jsonl', help='落盘 JSONL 文件名（多客户端并行时用独立文件）')
    a = ap.parse_args()

    jsonl_path = os.path.join(W, 'data', a.jsonl_name)
    combos = load_combos(a.client, only_supported=not a.all_combos)
    done = load_done([jsonl_path, JSONL])
    jobs = []
    for c in combos:
        for rnd in range(1, a.rounds + 1):
            for task in TASKS:
                k = key(c, task, rnd)
                if k not in done:
                    jobs.append((c, task, rnd, k))
    if a.limit:
        jobs = jobs[:a.limit]
    total_grid = len(combos) * len(TASKS) * a.rounds
    print('combos=%d grid=%d done=%d todo=%d workers=%d' %
          (len(combos), total_grid, len(done), len(jobs), a.workers), flush=True)

    def one(job):
        c, task, rnd, k = job
        res = call(c, task['prompt'])
        score, passed, rework, detail = grade(task, res['text'])
        u = res['usage']
        hit = round(min(100, u['cached_tokens'] / u['input_tokens'] * 100), 1) if u['input_tokens'] else 0
        row = {
            '日期': datetime.now().strftime('%Y-%m-%d'),
            '客户端': c['client'], '模型版本': c['version'],
            '推理档位': c['effort'], '模型ID': c['model_id'],
            '任务类型': task['category'],
            '输入tok': u['input_tokens'], '输出tok': u['output_tokens'],
            '缓存命中%': hit, '缓存写入tok': u.get('cache_write_tokens', 0),
            '耗时s': res['sec'], '一次通过': passed, '返工次数': rework,
            '质量分1-5': score, '判定明细': detail, '轮次': rnd,
            '状态': 'ok' if res['rc'] == 0 and res['text'] else '异常',
        }
        return {'key': k, 'row': row, 'rc': res['rc'], 'stderr_tail': res['stderr_tail']}

    valid_n = fail_n = 0
    with open(jsonl_path, 'a', encoding='utf-8') as f, open(FAIL_PATH, 'a', encoding='utf-8') as ff:
        with concurrent.futures.ThreadPoolExecutor(max_workers=a.workers) as ex:
            for i, d in enumerate(ex.map(one, jobs), 1):
                r = d['row']
                valid = (d['rc'] == 0 and r['状态'] == 'ok'
                         and (r['输入tok'] > 0 or r['输出tok'] > 0))
                if valid:
                    f.write(json.dumps(d, ensure_ascii=False) + '\n')
                    f.flush()
                    valid_n += 1
                else:
                    ff.write(json.dumps(d, ensure_ascii=False) + '\n')
                    ff.flush()
                    fail_n += 1
                if i % 16 == 0 or i == len(jobs):
                    print('[%d/%d] %s %s/%s %s R%d score=%d in=%d out=%d %.1fs %s' %
                          (i, len(jobs), r['客户端'], r['模型版本'], r['推理档位'],
                           r['任务类型'], r['轮次'], r['质量分1-5'],
                           r['输入tok'], r['输出tok'], r['耗时s'],
                           'OK' if valid else 'FAIL:' + d['stderr_tail'][:80]),
                          flush=True)
    print('VALID=%d FAILED=%d (failures -> %s)' % (valid_n, fail_n, FAIL_PATH), flush=True)
    out_csv = os.path.join(W, 'data', a.csv_name)
    n = export_csv(out_csv)
    print('EXPORTED rows=%d -> %s' % (n, out_csv), flush=True)


if __name__ == '__main__':
    main()
