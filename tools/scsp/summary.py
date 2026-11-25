"""One line per case from its compare.json (tools/scsp/compare.py), as a Markdown table: what the report quotes.

    python tools/scsp/summary.py CASE_DIR ...
"""
import os, sys, json


def main():
    print('| case | notes | notes exact | samples equal | SER dB | note SER min / p5 / median | block SER p5 / median | max diff |')
    print('|---|---|---|---|---|---|---|---|')
    for d in sys.argv[1:]:
        c = json.load(open(os.path.join(d, 'compare.json')))
        n = c['per_note']
        ex = sum(1 for p in n if p['ser_db'] is not None and p['ser_db'] >= 99)
        ns, bs = c.get('notes', {}), c.get('blocks', {})
        print(f"| {os.path.basename(d.rstrip('/'))} | {len(n)} | {ex} | {100 * c['equal']:.2f}% | "
              f"{c['ser_db'] or 0:.1f} | {ns.get('min', 0):.1f} / {ns.get('p5', 0):.1f} / {ns.get('median', 0):.1f} | "
              f"{bs.get('p5', 0):.1f} / {bs.get('median', 0):.1f} | {c['max_diff']} |")


if __name__ == '__main__':
    main()
