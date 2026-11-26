"""Films, PC against Beetle (P5 media): the pictures a film decodes and when each comes, from the runs of media.py with
--hash on the film player's picture buffer (X009: 0x0603D410, 320 x 224 x 4 bytes; X049: its own buffer).

    python -I tools/p5_media/films.py pictures OUTDIR START_MARK END_MARK [--hash-index K]

For the film between the two marks (each side's own frames, from its pc.log / emu.log): the decoded pictures in order
(each distinct CRC of the picture buffer as it appears), the frame each first appears at counted from the first
picture, and whether both sides decode the same pictures in the same order and at the same moments (pictures paced by
the stream's play position: a difference means picture and sound would part). Prints one JSON line.
"""
import os, sys, json, argparse
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import media


def read_hash(path, k):
    out = []
    for ln in open(path):
        p = ln.split()
        if len(p) > 2 + k: out.append((int(p[0]), p[2 + k]))     # (a killed run's last line can be cut short)
    return out


def pictures(hashes, start, end):
    """[(frame, crc)] of the pictures shown first within [start, end], in order (a picture seen before is a repeat
    only when it comes back after another one: kept, as the film's own order)"""
    seq, cur = [], None
    for fr, c in hashes:
        if fr < start: cur = c; continue
        if fr > end: break
        if c != cur: seq.append((fr, c)); cur = c
    return seq


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('outdir'); ap.add_argument('start'); ap.add_argument('end')
    ap.add_argument('--hash-index', type=int, default=0)
    ap.add_argument('--pc', default='pc'); ap.add_argument('--emu', default='emu')
    a = ap.parse_args()
    res = {}
    seqs = {}
    for side in (a.pc, a.emu):
        mk = media.marks(os.path.join(a.outdir, side + '.log'))
        s, e = mk[a.start], mk[a.end]
        seq = pictures(read_hash(os.path.join(a.outdir, side + '.hash'), a.hash_index), s, e)
        seqs[side] = seq
        res[side] = dict(start=s, end=e, frames=e - s, pictures=len(seq),
                         first_picture=seq[0][0] - s if seq else None)
    p, q = seqs[a.pc], seqs[a.emu]
    # a frame's end can fall inside a picture's decode (the decoder runs as fast as it can, between frames): such a
    # half-decoded buffer is one side's alone. The pictures both sides hold at some frame's end are the decoded ones
    both = {c for _, c in p} & {c for _, c in q}
    res['pc_only_states'] = sum(1 for _, c in p if c not in both)
    res['emu_only_states'] = sum(1 for _, c in q if c not in both)
    p = [x for x in p if x[1] in both]
    q = [x for x in q if x[1] in both]
    res['common_pictures'] = len(both)
    pc_crcs, emu_crcs = [c for _, c in p], [c for _, c in q]
    common = 0
    while common < min(len(p), len(q)) and pc_crcs[common] == emu_crcs[common]: common += 1
    res['same_order_prefix'] = common
    res['same_pictures'] = pc_crcs == emu_crcs
    if common:
        p0, q0 = p[0][0], q[0][0]
        d = [(p[i][0] - p0) - (q[i][0] - q0) for i in range(common)]
        res['timing_pc_minus_beetle_frames'] = dict(min=min(d), max=max(d),
                                                    within_1=sum(1 for x in d if abs(x) <= 1), of=len(d))
        hist = {}
        for x in d: hist[x] = hist.get(x, 0) + 1
        res['timing_histogram'] = dict(sorted(hist.items()))
    if common < min(len(p), len(q)):
        res['first_difference'] = dict(index=common, pc=p[common], emu=q[common])
    if len(p) != len(q):
        res['tail'] = dict(pc=p[common:common + 3], emu=q[common:common + 3])
    print(json.dumps(res))


if __name__ == '__main__':
    main()
