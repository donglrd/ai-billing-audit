#!/usr/bin/env python3
"""S1 基准实测采集器：同一批 8 类任务 × 三个本地 CLI，采集真实 token 与客观质量分。"""
import csv, json, os, re, subprocess, sys, tempfile, time, concurrent.futures
from datetime import datetime

W = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TASKS = json.load(open(os.path.join(W, 'data/benchmark_tasks.json'), encoding='utf-8'))
CSV_PATH = os.path.join(W, 'data/tasks.csv')
ROUND = 2 if '--round2' in sys.argv else 1
RAW_PATH = os.path.join(W, 'data/benchmark_raw.jsonl' if ROUND == 1 else 'data/benchmark_raw_r2.jsonl')

MODELS = {
    'gpt(codex)': {'cmd': ['codex', 'exec', '--skip-git-repo-check', '--json'], 'stdin': True},
    'claude': {'cmd': ['claude', '-p', None, '--output-format', 'json'], 'stdin': False},
    'gemini(agy)': {'cmd': ['agy', '-p', None, '--output-format', 'json'], 'stdin': False},
}

def extract_code(text):
    m = re.search(r'```(?:python|py)?\s*\n(.*?)```', text, re.S)
    src = m.group(1) if m else text
    lines = []
    for l in src.splitlines():
        s = l.strip()
        if s in ('```', '```python', '```py'):
            continue
        if not s:
            lines.append('')
            continue
        lines.append(l)
    return '\n'.join(lines).strip()

def run_python(code, timeout=6):
    with tempfile.TemporaryDirectory() as d:
        try:
            r = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True,
                               timeout=timeout, cwd=d)
            return r.returncode == 0, (r.stdout + r.stderr).strip()[:300]
        except subprocess.TimeoutExpired:
            return False, 'TIMEOUT'
        except Exception as e:
            return False, repr(e)

def grade(task, text):
    ct = task['check_type']
    low = text.lower()
    detail = []
    if ct == 'python_assert':
        src = extract_code(text)
        if task.get('forbid') and any(f in src for f in task['forbid']):
            detail.append('命中禁用写法')
            return 3, 0, 2, '; '.join(detail)
        if task.get('harness'):
            code = task['harness'].replace('__CODE__', repr(src)) + '\n' + task['assert_code']
        else:
            code = src + '\n' + task['assert_code']
        ok, info = run_python(code)
        detail.append('断言通过' if ok else '断言失败: ' + info)
        if ok:
            extra = len(text) > len(src) * 1.8 + 80
            score = 4 if extra else 5
            return score, 1 if score >= 4 else 0, 0 if score == 5 else 1, '; '.join(detail)
        return 2, 0, 3, '; '.join(detail)

    if ct == 'pytest_style':
        hits = sum(1 for k in task['need_keywords'] if k in text)
        asserts = len(re.findall(r'\bassert\b', text)) + len(re.findall(r'\bdef test_', text))
        full = hits == len(task['need_keywords']) and asserts >= task['min_asserts']
        if full:
            extra = len(text.splitlines()) > 45
            score = 4 if extra else 5
            return score, 1, 0 if score == 5 else 1, f'关键词 {hits}/{len(task["need_keywords"])}，断言/用例 {asserts}'
        score = max(1, min(3, hits + (1 if asserts >= 2 else 0)))
        return score, 0, 5 - score, f'关键词 {hits}/{len(task["need_keywords"])}，断言/用例 {asserts}'

    if ct == 'keywords':
        total = len(task['need_keywords_any'])
        hits = sum(1 for group in task['need_keywords_any'] if any(k.lower() in low for k in group))
        score = 1 if hits == 0 else min(5, 1 + round(4 * hits / total))
        return score, 1 if score >= 4 else 0, 0 if score == 5 else 5 - score, f'命中 {hits}/{total} 组'

    if ct == 'order_keywords':
        groups = len(task['need_keywords_any'])
        hits = sum(1 for group in task['need_keywords_any'] if any(k.lower() in low for k in group))
        pos = [low.find(k) for k in task['ordered_keywords']]
        ordered = all(p >= 0 for p in pos) and pos == sorted(pos)
        ok = hits == groups and ordered
        score = 5 if ok else (3 if hits == groups else max(1, hits))
        return score, 1 if ok else 0, 0 if ok else 5 - score, f'命中 {hits}/{groups}，顺序正确={ordered}'

    if ct == 'clean_lines':
        lines = [l.strip().strip('-*. ').strip() for l in text.splitlines()]
        lines = [l for l in lines if l]
        exp = task['expected']
        if lines == exp:
            return 5, 1, 0, '完全匹配'
        if sorted(lines) == sorted(exp):
            return 4, 1, 1, '内容正确顺序不同'
        common = len(set(lines) & set(exp))
        score = max(1, min(3, common))
        return score, 0, 5 - score, f'命中 {common}/{len(exp)} 行'

    return 1, 0, 4, '未知判定类型'

def parse_usage(model, stdout):
    usage = {'input_tokens': 0, 'output_tokens': 0, 'cached_tokens': 0, 'cache_write_tokens': 0}
    text = ''
    if model == 'gpt(codex)':
        for line in stdout.splitlines():
            try:
                obj = json.loads(line)
            except Exception:
                continue
            if obj.get('type') == 'turn.completed':
                u = obj.get('usage', {})
                usage['input_tokens'] = u.get('input_tokens', 0)
                usage['output_tokens'] = u.get('output_tokens', 0) + u.get('reasoning_output_tokens', 0)
                usage['cached_tokens'] = u.get('cached_input_tokens', 0)
                usage['cache_write_tokens'] = u.get('cache_write_input_tokens', 0)
            item = obj.get('item', {})
            if obj.get('type') == 'item.completed' and item.get('type') == 'agent_message':
                text += item.get('text', '')
    else:
        obj = None
        for line in reversed(stdout.splitlines()):
            try:
                cand = json.loads(line)
                if isinstance(cand, dict) and 'usage' in cand:
                    obj = cand
                    break
            except Exception:
                continue
        if obj:
            u = obj.get('usage', {})
            usage['input_tokens'] = u.get('input_tokens', 0)
            usage['output_tokens'] = u.get('output_tokens', 0)
            usage['cached_tokens'] = u.get('cache_read_input_tokens', u.get('cache_read_tokens', 0))
            usage['cache_write_tokens'] = u.get('cache_creation_input_tokens', 0)
            text = obj.get('result', obj.get('response', ''))
    return text.strip(), usage

def call_model(model, prompt):
    cfg = MODELS[model]
    base = [x for x in cfg['cmd'] if x is not None]
    cmd = base if cfg['stdin'] else [base[0], base[1], prompt] + base[2:]
    t = time.time()
    try:
        r = subprocess.run(cmd, input=(prompt if cfg['stdin'] else None),
                           capture_output=True, text=True, timeout=180, cwd=W)
        sec = round(time.time() - t, 1)
        text, usage = parse_usage(model, r.stdout)
        if not text:
            text = r.stdout.strip()[-500:]
        return {'rc': r.returncode, 'sec': sec, 'text': text, 'usage': usage,
                'stderr_tail': r.stderr.strip()[-200:]}
    except subprocess.TimeoutExpired:
        return {'rc': -1, 'sec': round(time.time() - t, 1), 'text': '',
                'usage': {'input_tokens': 0, 'output_tokens': 0, 'cached_tokens': 0, 'cache_write_tokens': 0},
                'stderr_tail': 'TIMEOUT'}

def run_model(model):
    out = []
    for task in TASKS:
        res = call_model(model, task['prompt'])
        score, passed, rework, detail = grade(task, res['text'])
        u = res['usage']
        hit = round(min(100, u['cached_tokens'] / u['input_tokens'] * 100), 1) if u['input_tokens'] else 0
        row = {
            '日期': datetime.now().strftime('%Y-%m-%d'),
            '模型': model,
            '任务类型': task['category'],
            '输入tok': u['input_tokens'],
            '输出tok': u['output_tokens'],
            '缓存命中%': hit,
            '耗时s': res['sec'],
            '一次通过': passed,
            '返工次数': rework,
            '质量分1-5': score,
            '备注': f"R{ROUND} | {task['id']} | {detail} | rc={res['rc']}"
        }
        out.append(row)
        raw = {'task': task['id'], 'model': model, 'row': row,
               'response': res['text'][:1200], 'stderr_tail': res['stderr_tail']}
        print(f"[{model}] {task['id']} score={score} pass={passed} in={u['input_tokens']} out={u['output_tokens']} {res['sec']}s | {detail}", flush=True)
        with open(RAW_PATH, 'a', encoding='utf-8') as f:
            f.write(json.dumps(raw, ensure_ascii=False) + '\n')
    return out

def main():
    if ROUND == 1 and os.path.exists(RAW_PATH):
        os.remove(RAW_PATH)
    rows = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
        for got in ex.map(run_model, MODELS.keys()):
            rows.extend(got)
    with open(CSV_PATH, 'a' if ROUND == 2 else 'w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        if ROUND == 1:
            w.writeheader()
        w.writerows(rows)
    print('\n=== SUMMARY ===')
    for m in MODELS:
        sub = [r for r in rows if r['模型'] == m]
        print(f"{m}: n={len(sub)}, 一次通过={sum(r['一次通过'] for r in sub)}/{len(sub)}, "
              f"均分={sum(r['质量分1-5'] for r in sub)/len(sub):.2f}, "
              f"总输入={sum(r['输入tok'] for r in sub)}, 总输出={sum(r['输出tok'] for r in sub)}, "
              f"总耗时={sum(r['耗时s'] for r in sub):.1f}s")

if __name__ == '__main__':
    main()
