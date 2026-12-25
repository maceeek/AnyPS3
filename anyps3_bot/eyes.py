"""Eyes and memory of the autonomous bot: the collision world of the running game -> map (nav.c). Read-only on the game side."""
import array,ctypes as ct,math,os,subprocess,tempfile,time
from pathlib import Path
from . import collision
from .game import Game
def library():
    """nav.c compiled for this machine; kept in the temporary directory of the process."""
    d=tempfile.TemporaryDirectory(prefix='anyps3-bot-');so=d.name+'/nav.so'
    subprocess.run(['cc','-O3','-march=native','-shared','-fPIC',str(Path(__file__).with_name('nav.c')),'-o',so,'-lm'],check=True)
    l=ct.CDLL(so);l.folder=d;return l
L=library();F=ct.c_float
L.begin.argtypes=[F,F,F];L.here.argtypes=[F,F,F];L.tris.argtypes=[ct.c_void_p,ct.c_int,ct.c_int];L.probe.argtypes=[F,F,F,ct.c_void_p];L.forget.argtypes=[F];L.deadly.argtypes=L.safe.argtypes=L.barrier.argtypes=L.edge.argtypes=L.wall.argtypes=[F,F,F];L.keep.argtypes=[F,F,F,F];L.watch_begin.argtypes=[F,F];L.watch.argtypes=[ct.c_void_p,ct.c_int];L.watch_end.argtypes=[F,ct.c_void_p,ct.c_int];L.cells.argtypes=[ct.c_void_p,ct.c_int,ct.c_int]
L.mark.argtypes=[F,F,F,ct.c_int,F,ct.c_int];L.surface.argtypes=[F,F,F,F,F,ct.c_void_p]
L.plan.argtypes=[ct.c_void_p,ct.c_void_p,ct.c_int,ct.c_int,ct.c_void_p,ct.c_void_p,ct.c_int,ct.c_void_p]
L.topview.argtypes=[F,F,ct.c_char_p]
class Thing:pass
class Eyes(Game):
    R=38                                  # look this far for objects
    CARRY=3.0                             # m/s: a surface that moves faster throws the hero off
    def __init__(s,directory,trigger):
        super().__init__(directory,trigger);s.t0=time.time();s.worlds=0;s.moved={};s.lasting={};s.sig={};s.world=None;s.load()
    def key(s):return s.read(collision.ROOT,8)
    def say(s,*a):print(*a,flush=True)
    def load(s):
        s.world_key=s.key();s.sig={};s.lasting={};s.moved={};s.rests={};s.turns={}      # rests: positions a body returns to; turns: how often it changed between moving and resting
        st=collision.load(s.read,s.regions);s.world=array.array('f',[c for t in st.triangles() for p in t[:3] for c in p]);s.static=st
    def look(s,present=False):
        """Rebuild the map around the hero from the present state of the world; objects that are just moving are left out.
        Positions where a body rests from time to time are included, unless only the present state is asked for."""
        now=time.time()
        if s.key()!=s.world_key:s.say('NEW WORLD');s.load();s.worlds+=1
        x,y,z=s.pos();speed=s.speeds(x,z) if s.lasting else {};L.begin(x,y,z);a=s.world;L.tris(a.buffer_info()[0],len(a)//9,0);s.bodies=[]
        for b in collision.dynamic(s.read,near=(x,z,s.R)):
            if not b.tris:continue
            P=[p for t in b.tris for p in t[:3]];lo=[min(p[i] for p in P) for i in range(3)];hi=[max(p[i] for p in P) for i in range(3)];size=max(h-l for h,l in zip(hi,lo));c=[(h+l)/2 for h,l in zip(hi,lo)]
            if size<2 and math.hypot(c[0]-x,c[2]-z)<.7 and abs(c[1]-y-.5)<1:continue                     # the hero
            sig=tuple(round(v,1) for p in P[::max(1,len(P)//40)] for v in p);old=s.sig.get(b.index)
            if old and len(old)==len(sig) and max(abs(u-v) for u,v in zip(old,sig))>.15 or old and len(old)!=len(sig):s.moved[b.index]=now;s.sig[b.index]=sig
            elif not old:s.sig[b.index]=sig
            m=s.moved.get(b.index,0);o=Thing();o.index,o.size,o.centre,o.moving,o.lo,o.hi=b.index,size,c,now-m<.3,lo,hi;o.kind=2 if size<1.8 else 3 if now-m<45 or s.turns.get(b.index,(0,0))[1]>=2 else 1;s.bodies.append(o)
            was=s.turns.get(b.index)
            if (was or m) and (was is None or was[0]!=o.moving):s.turns[b.index]=(o.moving,was[1]+1 if was else 0)
            if not present:
                for r in s.rests.get(b.index,()):L.cells(r[0].buffer_info()[0],len(r[0])//3,3)
            if o.moving or b.index in s.lasting:
                k=s.lasting.get(b.index)
                if k and math.dist(k[0],c)<1:
                    if speed.get(b.index,0)<s.CARRY:L.cells(k[1].buffer_info()[0],len(k[1])//3,4)
                    continue
                s.lasting.pop(b.index,None)
                if o.moving:continue
            f=array.array('f',[v for p in P for v in p]);L.tris(f.buffer_info()[0],len(b.tris),o.kind)
        L.finish();return len(s.bodies)
    def cycle(s,index,limit=20,ready=lambda:True):
        """Watch one body that moves and rests in turns until a position repeats; remember where and for how long it rests."""
        x,y,z=s.pos();t0=time.time();last=None;group=[];found=[];done=False
        def close():
            nonlocal done
            if len(group)<4 or group[-1][0]-group[0][0]<.8:return
            f=group[0][1];lasts=group[-1][0]-group[0][0]
            for r in found:
                if len(r[1])==len(f) and max(abs(u-v) for u,v in zip(r[1],f))<.1:r[2]=max(r[2],lasts);done=True;return
            L.watch_begin(x,z)
            for g in group[:3]:L.watch(g[1].buffer_info()[0],len(g[1])//9)
            out=(F*(3*20000))();n=L.watch_end(.9,out,20000);found.append([array.array('f',out[:3*n]),f,lasts])
        while time.time()-t0<limit and not done and ready() and (found or len(group)>3 or time.time()-t0<7):     # one that never rests is not worth more
            b=next(iter(collision.dynamic(s.read,only=(index,))),None);now=time.time()
            f=array.array('f',[v for t in b.tris for p in t[:3] for v in p]) if b else None
            if f and last and len(f)==len(last) and max(abs(u-v) for u,v in zip(f,last))<.03:group.append((now,f))
            else:close();group=[]
            last=f;time.sleep(.08)
        close();s.rests[index]=[r for r in found if len(r[0])];return [(len(r[0])//3,round(r[2],1)) for r in s.rests[index]]
    def speeds(s,x,z,dt=.04):
        """How fast the surfaces of the known moving bodies are right now (the fastest corner of each), m/s."""
        one={b.index:b.tris for b in collision.dynamic(s.read,near=(x,z,s.R)) if b.index in s.lasting};t=time.time();time.sleep(dt);t=time.time()-t
        two={b.index:b.tris for b in collision.dynamic(s.read,near=(x,z,s.R)) if b.index in s.lasting}
        return {i:max((math.dist(p,q) for a,b in zip(one[i],two[i]) for p,q in zip(a[:3],b[:3])),default=0)/t for i in one if i in two}
    def watch(s,seconds=5,r=16,ready=lambda:True):
        """Look at the moving things around for a while and remember the surfaces that stay in spite of the movement."""
        x,y,z=s.pos();t0=time.time();H={}
        while time.time()-t0<seconds and ready():
            for b in collision.dynamic(s.read,near=(x,z,r)):
                P=[p for t in b.tris for p in t[:3]]
                if not P:continue
                lo=[min(p[i] for p in P) for i in range(3)];hi=[max(p[i] for p in P) for i in range(3)]
                if max(h-l for h,l in zip(hi,lo))>2:H.setdefault(b.index,[]).append((array.array('f',[v for p in P for v in p]),[(h+l)/2 for h,l in zip(hi,lo)]))
            time.sleep(.15)
        out=(F*(3*20000))();found=[]
        for i,h in H.items():
            if len(h)<6 or max(max(abs(u-v) for u,v in zip(h[0][0],q[0])) if len(h[0][0])==len(q[0]) else 9 for q in h)<.15:continue
            L.watch_begin(x,z)
            for q in h:L.watch(q[0].buffer_info()[0],len(q[0])//9)
            n=L.watch_end(.9,out,20000)
            if n>8:s.lasting[i]=(h[-1][1],array.array('f',out[:3*n]));found.append((i,n))
        return found
    def plan(s,far,goal=None):
        fa=(F*(3*max(1,len(far))))(*[v for p in far for v in p]);out=(F*(5*400))();info=(F*4)()
        n=L.plan((F*3)(*s.pos()),fa,len(far),1 if goal else 0,(F*3)(*(goal or (0,0,0))),out,400,info)
        return [tuple(out[5*i:5*i+5]) for i in range(n)],[round(v,2) for v in info[:3]]
    def top(s,name,y=(-4,6),path=()):
        x,h,z=s.pos();w=320;b=ct.create_string_buffer(w*w*3);L.topview(h+y[0],h+y[1],b);x0=math.floor(x/.25)*.25-w/8;z0=math.floor(z/.25)*.25-w/8;dr=[]
        px=lambda q:((q[0]-x0)*4,(q[2]-z0)*4)
        for p in path:u,v=px(p);dr+=['-fill','yellow' if p[3]<1 else 'magenta','-draw',f'rectangle {u-1},{v-1} {u+1},{v+1}']
        u,v=px((x,h,z));subprocess.run(['magick','-size',f'{w}x{w}','-depth','8','rgb:-','-fill','red','-draw',f'circle {u},{v} {u+2},{v}']+dr+['-filter','point','-resize','300%',str(name)],input=b.raw)
