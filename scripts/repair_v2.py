#!/usr/bin/env python3
"""清理 S1b P3 采集中的空响应/失败行，并统计失败原因。

用法：python3 scripts/repair_v2.py --apply
默认 dry-run 只统计不修改。
"""
import argparse
import collections
import glob
import json
import os
import shutil

W = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(W, 'data')


def bad(d):
    r = d.get('row', {})
    return (d.get('rc') != 0 or r.get('状态') != 'ok'
            or (r.get('输入tok') == 0 and r.get('输出tok') == 0)
            or r.get('质量分1-5') == 1 and r.get('判定明细', '').startswith('空响应'))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--apply', action='store_true')
    a = ap.parse_args()
    files = sorted(glob.glob(os.path.join(DATA, 'tasks_v2*.jsonl')))
    files = [f for f in files if not f.endswith('_failures.jsonl')]
    total = good = 0
    reasons = collections.Counter()
    for fp in files:
        rows = [json.loads(l) for l in open(fp, encoding='utf-8') if l.strip()]
        keep = []
        for d in rows:
            total += 1
            if bad(d):
                tail = (d.get('stderr_tail') or '')[-200:]
                detail = (d.get('row', {}).get('判定明细') or '')[:120]
                reasons[(d.get('rc'), tail[:80] or detail[:80])] += 1
            else:
                good += 1
                keep.append(d)
        print(os.path.basename(fp), 'rows=%d good=%d bad=%d' % (len(rows), len(keep), len(rows) - len(keep)))
        if a.apply and len(keep) != len(rows):
            shutil.copy(fp, fp + '.bak')
            with open(fp, 'w', encoding='utf-8') as f:
                for d in keep:
                    f.write(json.dumps(d, ensure_ascii=False) + '\n')
            print('  -> cleaned, backup:', os.path.basename(fp) + '.bak')
    print('TOTAL=%d GOOD=%d BAD=%d' % (total, good, total - good))
    print('TOP FAILURE REASONS:')
    for k, v in reasons.most_common(8):
        print(' ', v, k)
    if not a.apply:
        print('(dry-run; add --apply to clean)')


if __name__ == '__main__':
    main()
