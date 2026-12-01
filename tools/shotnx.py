import sys, glob, os
import numpy as np
from PIL import Image
# window shots: box-reduce the Nx shot to 1x (factor f), compare with the 1x shot reduced the same, envelope metric (3x3) thresh T
def load(p): return np.asarray(Image.open(p).convert('RGB')).astype(int)
def reduce(a, f): h,w,_=a.shape; return a[:h//f*f,:w//f*f].reshape(h//f,f,w//f,f,3).mean(axis=(1,3))
def odd(a1, an, T):
    h,w,_=a1.shape
    pad=np.pad(a1,((1,1),(1,1),(0,0)),mode='edge')
    stack=np.stack([pad[dy:dy+h,dx:dx+w] for dy in range(3) for dx in range(3)])
    lo=stack.min(0); hi=stack.max(0)
    return ((an<lo-T)|(an>hi+T)).any(axis=2)
dir1, dirn, f, T = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
for p1 in sorted(glob.glob(dir1+'/*.png')):
    fr=os.path.basename(p1).split('_')[1]
    pn=glob.glob(dirn+'/sf3pc_%s_*.png'%fr)[0]
    a1=load(p1); an=load(pn)
    r1=reduce(a1, a1.shape[0]//240); rn=reduce(an, an.shape[0]//240)
    m=odd(r1,rn,T)
    print(fr, 'odd', int(m.sum()), 'of', m.size)
