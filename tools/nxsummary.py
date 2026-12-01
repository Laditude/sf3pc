"""Summarises `vdpgpu --nx` output (the NX,name,scale,odd,dots lines of its stdout): totals per scale and the worst snapshots.

    python -I tools/nxsummary.py before.csv [after.csv] [--top 10]
"""
import sys, collections

def load(p):
    d = collections.defaultdict(dict)
    for line in open(p, encoding='utf-8', errors='replace'):
        if line.startswith('NX,'):
            _, name, sc, odd, dots = line.strip().split(',')
            d[int(sc)][name] = int(odd)
    return d

def main():
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    top = 10
    if '--top' in sys.argv: top = int(sys.argv[sys.argv.index('--top') + 1]); args = [a for a in args if a != str(top)]
    sets = [load(a) for a in args]
    for sc in sorted(sets[0]):
        print('scale %dx' % sc)
        for a, d in zip(args, sets):
            v = d[sc]
            print('  %-30s snapshots %d, with odd dots %d, total odd dots %d, worst %d' % (a, len(v), sum(1 for x in v.values() if x), sum(v.values()), max(v.values()) if v else 0))
        worst = sorted(sets[-1][sc].items(), key=lambda kv: -kv[1])[:top]
        for n, x in worst:
            print('    %-60s %s' % (n, ' -> '.join(str(s[sc].get(n, '-')) for s in sets)))
main()
