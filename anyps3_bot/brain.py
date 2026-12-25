"""Autonomous level bot: look -> map -> plan -> move -> learn. No room, route or object of the level is written here."""
import argparse,ctypes as ct,math,struct,threading,time
from pathlib import Path
from . import collision
from .eyes import Eyes,F,L
from .memory import Memory
HP=0x40e7836c                         # health of the hero, big-endian float
class Radar:
    """Follows the bounding boxes of the bodies and tells which of them behave like a living thing: of its size and moving by themselves."""
    SMALL,LARGE=1.5,3.4                # m; smaller: debris and shots, larger: machines and platforms
    def __init__(s):s.tracks={}
    def feed(s,t,boxes):
        new={}
        for i,(c,size) in boxes.items():
            if s.SMALL<=size<=s.LARGE:
                h=[v for v in s.tracks.get(i,()) if t-v[0]<6];new[i]=h+[(t,c)]
        s.tracks=new
    def living(s,p,r,t,up=2.2):
        """[(distance, body, centre)] of the living things within r of p, nearest first."""
        out=[]
        for i,h in s.tracks.items():
            c=h[-1][1];d=math.hypot(c[0]-p[0],c[2]-p[2])
            if .35<d<=r and abs(c[1]-p[1]-.8)<=up and t-h[-1][0]<1 and max(math.dist(c,v[1]) for v in h)>.3:out.append((d,i,c))
        return sorted(out)
class Machines:
    """Follows the big bodies and remembers where they come to rest again and again: such a thing may carry the hero, also while it is away."""
    BIG,REST,LONG=3.5,1.0,3.0          # m; s: a rest at all, a rest long enough to step on
    def __init__(s):s.now={};s.places={}
    def feed(s,t,boxes):
        for i,(c,size) in boxes.items():
            last=s.now.get(i)
            if last and math.dist(c,last[0])<.15:continue
            if last and last[2]>=s.BIG and t-last[1]>=s.REST:
                for p in s.places.setdefault(i,[]):
                    if math.dist(p[0],last[0])<.6:p[2]+=1;p[3]=max(p[3],t-last[1]);break
                else:s.places[i].append([last[0],last[2],1,t-last[1]])
            s.now[i]=(c,t,size)
    def carriers(s):
        """[(size, body, resting place)] of those that came back to a place and stay there for a while, the largest first."""
        return sorted(((p[1],i,p[0]) for i,l in list(s.places.items()) for p in list(l) if p[2]>1 and p[3]>=s.LONG),reverse=True)
class Brain(Eyes):
    def __init__(s,directory,trigger,out,memory=None):
        super().__init__(directory,trigger);s.out=Path(out);s.out.mkdir(parents=True,exist_ok=False);s.trail=[];s.fight=0;s.lasthp=s.hp();s.deaths=0;s.log=open(s.out/'log.txt','w')
        s.start=time.time();s.ground=s.back=s.near=s.pos();s.events=[];s.failed=[];s.aimed=None;s.mem=Memory(memory);s.remember();s.stuck=[];s.track=[];s.alive=True;s.radar=Radar();s.machines=Machines();s.known=[];s.asked=set();s.leave={};threading.Thread(target=s.monitor,daemon=True).start();threading.Thread(target=s.scan,daemon=True).start()
    def hp(s):return s.f32(HP,1)
    def say(s,*a):
        t=' '.join(str(round(v,2)) if isinstance(v,float) else str(v) for v in a);l=f'{time.time()-s.start:6.1f} {t}';print(l,flush=True);s.log.write(l+'\n');s.log.flush()
    def here(s):
        p=s.pos()
        if not s.footing(p):return
        if math.dist(p,s.near)>2:s.back,s.near=s.near,p             # where the hero came from
        if not s.trail or min(math.dist(p,q) for q in s.trail)>1.0:s.trail.append(p)
        if not s.transient() and (not s.known or min(math.dist(p,q) for q in s.known)>2):s.known.append(p)          # unlike the trail never forgotten
        L.safe(*p);L.mark(p[0],p[1],p[2],1,-.3,1);s.ground=p
    def feel(s):
        h=s.hp()
        if h<s.lasthp-.4 and h>0:
            s.fight=time.time();s.say('  hurt, hp',h,'near (distance, body):',[(round(d,1),i) for d,i,_ in s.radar.living(s.pos(),20,s.fight)][:4])
        s.lasthp=h;return h>0
    def buttons(s,t):return 'square' if time.time()-s.fight<5 and t%.45<.12 else ''
    def remember(s):
        """Experience of earlier runs in this level."""
        k=s.mem.enter(s.world)
        for x,y,z,n in k['deaths']:L.mark(x,y,z,0,min(3,.8*n),2)
        for x,y,z,n in k['depths']:L.deadly(x,y,z)
        s.openers=[tuple(q[:3]) for q in k['openers']]
        if any(k.values()):s.say('remembered from earlier runs:',len(k['deaths']),'deadly places,',len(k['depths']),'deadly depths,',len(s.openers),'places where pushing opened a way')
    def monitor(s):
        """Background: a sudden change of place is a respawn (or a scene). If it came from below the last floor, that depth is deadly.
        A death is counted once, when the health is gone or the hero is put back from below."""
        last=None;h0=5;died=0
        def death():
            nonlocal died
            if time.time()-died>8:
                s.deaths+=1;place=s.aimed or s.ground;s.mem.death(place[:3]);s.say('DEATH',s.deaths,'at',*last,'on the way to',*place[:3])
            died=time.time()
        while s.alive and not s.worlds:
            try:q=s.pos();h=s.hp()
            except OSError:return
            if abs(q[0])+abs(q[2])>1:
                if last:
                    if h<=0<h0:death()
                    if math.dist(q,last)>3.5:
                        s.events.append((last,q,s.ground))
                        if last[1]<s.ground[1]-1.2 and last[1]<q[1]:death()
                last=q
            h0=h;time.sleep(.015)
    def alive_game(s):
        """The process still has its memory (a killed or stopped game stays visible for a while)."""
        try:return len(s.read(collision.ROOT,8))==8
        except OSError:return False
    def scan(s):
        """Background: the radar and the memory of the machines."""
        while s.alive and not s.worlds:
            try:b=collision.boxes(s.read);t=time.time();s.radar.feed(t,b);s.machines.feed(t,b)
            except (OSError,struct.error):pass
            time.sleep(.12)
    def transient(s):
        """The hero stands on something that will not stay."""
        q=s.pos();o=F();return L.surface(q[0],q[2],q[1],-.4,.3,ct.byref(o)) >3
    def learn(s):
        while s.events:
            p,q,g=s.events.pop(0)
            if p[1]<g[1]-1.2:
                L.deadly(p[0],p[1],p[2]);s.mem.depth(p);s.say('  learned: below',p[1],'around',p[0],p[2],'is deadly')
    def fallen(s,landing=None,take=None):
        """A move ended below its way: wait until the hero is back in play, on a lower floor or at the respawn."""
        s.pad();n=s.deaths
        if landing and take:s.failed.append(landing[:3])
        s.say('FELL at',*s.pos(),'target',landing);s.say('   from',take,'flight',s.track[::12])
        if landing:L.mark(*landing[:3],0,1.0,10 if take and landing[1]<take[1]-2 else 2)
        t=time.time()
        while time.time()-t<20:
            q=s.pos()
            if s.hp()>0 and q[1]>-50:
                time.sleep(.4)
                if math.dist(q,s.pos())<.05 and s.hp()>0 and time.time()-t>1.5:break
            time.sleep(.1)
        time.sleep(.7);s.lasthp=s.hp();s.say('back at',*s.pos(),'after a death' if s.deaths>n else 'unhurt, on a lower floor')
    def walk(s,q,tol=.35,final=False,pace=1):
        """Steer to a neighbouring way point; True when there, None when blocked, False when fallen."""
        t0=time.time();last=(s.pos(),t0);hop=0;y0=s.pos()[1]
        while True:
            p=s.pos();d=math.hypot(q[0]-p[0],q[2]-p[2]);t=time.time()
            if not s.feel() or p[1]<min(y0,q[1])-2.2:return False
            if d<tol:return True
            if t-t0>2.5+d:s.blocked(p,q);return None
            b=s.buttons(t)
            if t-last[1]>.6:
                if math.hypot(p[0]-last[0][0],p[2]-last[0][2])<.25:
                    hop+=1
                    if hop>4:s.blocked(p,q);return None
                    for _ in range(12):s.stick(q[0]-p[0],q[2]-p[2],1,'square' if hop%2 else 'cross');time.sleep(.016)
                last=(p,t)
            s.stick(q[0]-p[0],q[2]-p[2],pace if not final or d>1.2 else .55,b);time.sleep(.012)
    def blocked(s,p,q):
        """The map shows a way that is none. The second time at the same place it is remembered as an obstacle."""
        if any(math.dist(p,b)<1.2 for b in s.stuck):
            d=math.hypot(q[0]-p[0],q[2]-p[2]) or 1;x,z=p[0]+(q[0]-p[0])/d*.5,p[2]+(q[2]-p[2])/d*.5;L.barrier(x,p[1],z);s.say('  learned: no way at',x,p[1],z)
        s.stuck.append(p)
    def footing_fresh(s,q):
        s.look();return s.bodies and s.footing(q)
    def footing(s,q):
        o=F();return any(L.surface(q[0]+i*.25,q[2]+k*.25,q[1],-.3,.12,ct.byref(o)) for i in (-1,0,1) for k in (-1,0,1))
    def fly(s,a,b):
        """Jump from way point a to way point b with as many boosts as the distance needs."""
        s.aimed=b;d=math.hypot(b[0]-a[0],b[2]-a[2]);dy=b[1]-a[1]
        n=0 if d<2.2 and dy<.8 else 1 if d<4 and dy<1.3 else 2 if d<6.8 and dy<1.8 else 3
        if any(math.dist(b[:3],f)<3 for f in s.failed):n=min(3,n+1+(d>3))          # it fell short here before: more lift
        gap=.8 if d>6 or n==3 and d>4.5 else .5;first=.42 if n>1 else .35
        ux,uz=(b[0]-a[0])/(d or 1),(b[2]-a[2])/(d or 1);t0=time.time();j=None;ys=[];tr=s.track=[]
        while time.time()-t0<9:
            q=s.pos();now=time.time()
            if abs(q[0])<1:time.sleep(.01);continue
            if not s.feel():return False
            if j is None:
                along=(q[0]-a[0])*ux+(q[2]-a[2])*uz
                if along>=-.12 or now-t0>1.2:j=now
                s.stick(a[0]+ux*.8-q[0],a[2]+uz*.8-q[2],1,'')
            else:
                e=now-j;last=first+(n-1)*gap
                press=e<.2 or (n and first<=e<last and (e-first)%gap<gap*.6) or (n and last<=e<last+(2.2 if n>1 else .25))
                r=math.hypot(b[0]-q[0],b[2]-q[2]);along=(q[0]-a[0])*ux+(q[2]-a[2])*uz
                below=q[1]<b[1]-.15 and dy>.9 and e<last+.8       # rise beside a higher platform, not under it
                if below and along>max(0,d-1.5):s.pad('cross' if press else '')
                else:s.stick(b[0]-q[0],b[2]-q[2],1 if r>.5 else .5 if r>.25 else 0,'cross' if press else '')
                if q[1]<min(a[1],b[1])-2:return False
                if e>last+2 and len(ys)>8 and q[1]<a[1]-1.5 and max(v[1] for v in ys)-min(v[1] for v in ys)<.012 and not s.footing_fresh(q):return False     # stuck without a floor: drowning
                tr.append((round(e,1),*[round(v,1) for v in q]))
                ys.append((now,q[1]));ys=[v for v in ys if now-v[0]<.3]
                if e>.55 and ys[-1][0]-ys[0][0]>.24 and max(v[1] for v in ys)-min(v[1] for v in ys)<.012 and (s.footing(q) or e>last+3):break
            time.sleep(.012)
        s.pad();time.sleep(.05);q=s.pos();return math.hypot(b[0]-q[0],b[2]-q[2])<1.6 and abs(q[1]-b[1])<.8 or None
    def fresh(s,b,wait=15):
        """A landing that comes and goes: watch it and leave right after it appeared, so that it lasts long enough."""
        out=F();here=lambda:bool(L.surface(b[0],b[2],b[1],-.35,.35,ct.byref(out)));t=time.time();gone=False;since=None
        while time.time()-t<wait:
            s.look(present=True)
            if not s.feel():return False
            if time.time()-s.fight<1:return False              # no standing around under attack
            h=here()
            if not h:gone=True;since=None
            elif since is None:since=time.time()
            if h and gone and time.time()-since>.5:s.say('  platform came back after',time.time()-t);return True
            time.sleep(.02)
        return here()
    def follow(s,path):
        """Execute a path up to and including its first real jump, or about 7 m of walking."""
        walked=0;p0=path[0]
        for i in range(1,len(path)):
            a,b=path[i-1],path[i];d=math.hypot(b[0]-a[0],b[2]-a[2])
            if b[3]>0:
                if d>1.3 or abs(b[1]-a[1])>.6:
                    if s.walk(a,.3,True) is False:return False,a
                    if b[4]==3:
                        s.pad()
                        if not s.fresh(b):return None,b
                    r=s.fly(a,b)
                    if r is False:return False,b
                    s.here();s.say('  jump',f'{d:.1f} m, dy {b[1]-a[1]:.1f}','->',*[round(v,1) for v in s.pos()],'ok' if r else 'MISSED')
                    if not r:L.mark(b[0],b[1],b[2],0,.7,2);s.failed.append(b[:3])
                    if b[4]>2 and r and i+1<len(path) and any(q[3]>0 for q in path[i+1:]):continue     # leave a moving platform at once
                    return r,b
                r=s.fly(a,b)
            else:
                s.aimed=b;rim=L.edge(*b[:3]);r=s.walk(b,.4 if rim==1 else .22,i==len(path)-1,.65 if rim==3 else 1)
            if r is False:return False,b
            if r is None:
                L.mark(b[0],b[1],b[2],0,1.0,2);s.pad();return None,b
            s.here();walked+=d
            if s.threat() and not s.transient():s.pad();return True,b
            if walked>7 and (L.edge(*s.pos())==1 or walked>14):break          # look around only where the floor is wide
        s.pad();return True,path[min(i,len(path)-1)]
    def threat(s,r=5):
        t=time.time();c=[e for e in s.radar.living(s.pos(),r if t-s.fight>3 else r+4,t) if s.leave.get(e[1],0)<t];return c[0] if c else None
    def firm(s,dx,dz,far=.8):
        """There is floor in that direction."""
        q=s.pos();d=math.hypot(dx,dz) or 1;o=F()
        return all(L.surface(q[0]+dx/d*f,q[2]+dz/d*f,q[1],-.6,.6,ct.byref(o)) for f in (far/2,far))
    def combat(s,limit=14):
        """A living thing is near: hit it, step aside before it hits back, stay on the floor."""
        t0=struck_at=time.time();h0=s.hp();n=hits=0;first=idle=None;side=1
        while time.time()-t0<limit and s.feel():
            if len(s.events) and s.events[-1][0][1]<s.ground[1]-1:break
            s.look();e=s.threat()
            if not e:break
            n+=1;i=e[1];first=first or i;t=time.time();h=s.hp();struck=False
            while time.time()-t<1.1 and s.feel():                  # attack
                e=next((v for v in s.radar.living(s.pos(),12,time.time()) if v[1]==i),None)
                if not e or s.hp()<h-.4:break
                q=s.pos();dx,dz=e[2][0]-q[0],e[2][2]-q[2];d=e[0];near=d<2.3
                go=(1 if d>1.4 else .35) if s.firm(dx,dz) else 0
                if near:struck=True
                elif not go:idle=idle or time.time()
                s.stick(dx,dz,go,'square' if near and (time.time()-t)%.34<.14 else '');time.sleep(.012)
            hits+=struck
            if idle and not struck and time.time()-idle>2:s.leave[i]=time.time()+10;idle=None;continue     # out of reach
            if struck:idle=None;struck_at=time.time()
            elif time.time()-struck_at>5:s.leave[i]=struck_at=time.time()+15;struck_at-=15;continue        # it keeps away or something is between
            t=time.time();wait=.75 if s.hp()>2 else 1.3             # step aside, longer with little health
            while time.time()-t<wait and s.feel():
                e=next((v for v in s.radar.living(s.pos(),12,time.time()) if v[1]==i),None)
                if not e or e[0]>4.5:break
                q=s.pos();ax,az=q[0]-e[2][0],q[2]-e[2][2];l=math.hypot(ax,az) or 1;ax/=l;az/=l
                for k in (.6*side,-.6*side,1.5*side,-1.5*side,2.4*side):
                    dx,dz=ax*math.cos(k)-az*math.sin(k),ax*math.sin(k)+az*math.cos(k)
                    if s.firm(dx,dz,1.1):break
                else:dx=dz=0
                s.stick(dx,dz,1 if dx or dz else 0,'');time.sleep(.012)
            side=-side
        s.pad()
        if n:
            s.say('  fought',first,'rounds',n,'of them in reach',hits,'hp',h0,'->',s.hp(),'after',time.time()-t0,'s')
            if time.time()-t0>=limit and s.hp()>=h0 and not hits:s.leave[first]=time.time()+30       # it does nothing and cannot be reached
    def moves(s):
        for a in range(4):
            q=s.pos();s.pad(lx=int(32767*math.cos(a*1.57)),ly=int(32767*math.sin(a*1.57)));time.sleep(.4);s.pad();time.sleep(.1)
            if math.dist(q,s.pos())>.4:return True
        return False
    def unlock(s):
        """The stick does not move the hero although a way is free: something is asked for. Look around with every shoulder button."""
        s.pad();t0=time.time()
        if s.moves():return True
        s.say('  the hero is held, looking around for what is asked');s.shot(str(s.out/'held.jpg'),900)
        for order in s.mem.orders(('','l1','r1','l2','r2'))+[('','l1','r1','l2','r2')]*2:
            tried=[]
            for b in order:
                tried.append(b)
                for pitch in (-.05,.3,-.35):
                    for i in range(12):
                        a=i*math.pi/6;s.aim(math.cos(a)*math.cos(pitch),math.sin(pitch),math.sin(a)*math.cos(pitch),buttons=b,t=1.2)
                    s.pad();time.sleep(.3)
                    if s.moves():break
                else:
                    for c in ('cross','triangle','circle','square'):s.tap(c,.1);time.sleep(.2)
                    if not s.moves():continue
                s.mem.freed(tried);s.say('  free again after',time.time()-t0,'s, tried in this order:',[v or 'none' for v in tried]);return True
        return False
    def push(s):
        """Feel along the end of the way: doors, openings and places that start something are not in the map."""
        s.aimed=None;p=s.pos();o=F();a0=math.atan2(p[2]-s.back[2],p[0]-s.back[0])
        for k in (0,1,-1,2,-2,3,-3,4):
            a=a0+k*math.pi/4;dx,dz=math.cos(a),math.sin(a);t=time.time();n=len(s.events)
            q=s.pos()
            if math.dist(p,q)>.4:s.walk((p[0],p[1],p[2]),.3,True);t=time.time()
            while time.time()-t<1.6:
                q=s.pos();s.feel()
                if time.time()-s.fight<1:s.pad();return False
                if len(s.events)>n or abs(q[0])<1:s.pad();s.say('  something started while pushing');time.sleep(2);return True
                if not L.surface(q[0]+dx*.6,q[2]+dz*.6,q[1],-.7,.7,ct.byref(o)) and not s.wall(q,dx,dz):break
                s.stick(dx,dz);time.sleep(.012)
            s.pad()
        return False
    def wall(s,q,dx,dz):
        return any(L.wall(q[0]+dx*d,q[1],q[2]+dz*d) for d in (.25,.5,.75))
    def await_machine(s):
        """Nothing new in reach: go where a big thing comes by again and again, and watch it for a whole turn. True when that was tried."""
        me=s.pos()
        for size,i,c in s.machines.carriers():
            if i in s.asked or s.rests.get(i):continue
            by=[q for q in s.known if math.hypot(q[0]-c[0],q[2]-c[2])<size/2+10 and abs(q[1]-c[1])<6 and math.dist(q,me)<34]
            if not by:continue
            s.asked.add(i);q=min(by,key=lambda q:math.dist(q,me));s.say('  body',i,'of',size,'m keeps coming back to',*c,', going to',*q)
            for _ in range(8):
                if math.dist(s.pos(),q)<2:break
                s.look();s.here();way,_=s.plan(s.trail,q)
                if not way or len(way)<2 or math.dist(way[-1][:3],q)>1.5:break
                r,b=s.follow(way)
                if r is False:s.fallen(b,way[0]);return True
                if s.threat() and not s.transient():s.combat()
            p=s.pos()
            if math.hypot(p[0]-c[0],p[2]-c[2])>size/2+14 or s.transient():s.say('  not reached');continue
            h=s.hp();s.say('  rests (cells, seconds):',s.cycle(i,ready=lambda:s.hp()>h-1.5));return True
        return False
    def gallery(s,every=10):
        def go():
            i=0
            while s.alive:
                try:s.shot(f'{s.out}/{i:04d}-{time.time()-s.start:06.0f}s.jpg',640)
                except Exception:pass
                i+=1;time.sleep(every)
        threading.Thread(target=go,daemon=True).start()
    def run(s,limit=600,stop=None):
        s.look();s.here();idle=held=lives=0;seen=set();pushed=[];redo=None;tried=None;done=[];same=(None,None,0)
        while time.time()-s.start<limit:
            if s.worlds:s.say('LEVEL LEFT: another world is loaded');return True
            if stop and stop(s):s.say('STOP CONDITION');return True
            if not s.feel():s.fallen();continue
            if s.deaths!=lives:
                lives=s.deaths
                pushed.clear();seen.clear();s.asked.clear();tried=redo=None;done.clear()        # the world is back in an earlier state: what was started before is not any more
            s.look();s.learn();s.here()
            transient=s.transient()                            # then on at once: no fight, no looking around
            if not transient and s.threat():s.combat();continue
            path,info=s.plan(s.trail)
            if not path:                                       # in the air, in a scene, or on something the map does not show
                q=s.pos();time.sleep(.5)
                if math.dist(q,s.pos())<.02 and s.bodies:L.here(*q);path,info=s.plan(s.trail)
            x,y,z=s.pos();turning=[b for b in s.bodies if b.size>3.5 and s.turns.get(b.index,(0,0))[1]>=2 and b.index not in s.rests and math.hypot(max(b.lo[0]-x,x-b.hi[0],0),max(b.lo[2]-z,z-b.hi[2],0))<14 and b.lo[1]<y+3 and b.hi[1]>y-4]
            if turning and L.edge(x,y,z)==1 and not transient and info[1]<12:                     # it moves and rests in turns: learn where
                h=s.hp();b=turning[0];s.say('  body',b.index,'moves and rests in turns, watching; rests (cells, seconds):',s.cycle(b.index,ready=lambda:s.hp()>h-1.5));continue
            if tried and path:                                 # did pushing at that place open a way?
                if len(s.rests)==tried[3] and info[0]>1.5*tried[1] and info[1]>tried[2]+6 and all(math.dist(q,tried[0])>3 for q in s.openers):s.openers.append(tried[0]);done.append(tried[0]);s.mem.opener(tried[0]);s.say('  learned: pushing at',*tried[0],'opens a way')
                tried=None
            if not redo and info[1]<7:                         # little new ahead: what opened a way before a death or in an earlier run is done again, once per life
                near=[q for q in s.openers if q not in done and math.dist(q,s.pos())<20]
                if near:redo=[min(near,key=lambda q:math.dist(q,s.pos())),0];done.append(redo[0])
            if redo:
                q=redo[0];redo[1]+=1;way,_=s.plan(s.trail,q)
                if math.dist(s.pos(),q)<1.5:s.say('  pushing again where it opened a way');redo=None;tried=(q,info[0],info[1],len(s.rests));s.push();continue
                if redo[1]>8 or not way or math.dist(way[-1][:3],q)>1.5:redo=None
                else:
                    s.say('  back to',*q,'where pushing opened a way');r,b=s.follow(way)
                    if r is False:s.fallen(b,way[0])
                    continue
            goal=path[-1] if path else None
            if path:
                L.keep(*goal[:3],4);p=s.pos()
                same=(p,goal,same[2]+1) if same[0] and math.dist(p,same[0])<.4 and math.dist(goal[:3],same[1][:3])<.4 else (p,goal,0)
                if same[2]>=3:                                 # as near as it gets: looked at, turn to something else
                    s.say('  no nearer to',*goal[:3],', leaving it');s.trail+=[goal[:3],p];L.keep(0,0,0,0);same=(None,None,0);continue
            s.say('at',*[round(v,1) for v in s.pos()],'hp',s.hp(),'cells',info[0],'score',info[1],'goal',[round(v,1) for v in goal[:3]] if goal else None,'jumps',sum(1 for p in path if p[3]>0 ),'bodies',len(s.bodies))
            if path and not transient and info[1]<4.5 and all(math.dist(s.pos(),q)>3 for q in pushed):   # the end of a way: is there more than the map shows?
                pushed.append(s.pos());tried=(s.pos(),info[0],info[1],len(s.rests));s.say('  end of the way, pushing on')
                if s.push():continue
                s.look()
                if not s.moves():s.unlock();continue
            if info[1]<7 and not transient:                                       # little new ahead: is there something big that moves and can carry the hero?
                x,y,z=s.pos();big=[b.index for b in s.bodies if b.moving and b.size>3.5 and b.index not in s.lasting and b.index not in seen and math.hypot(max(b.lo[0]-x,x-b.hi[0],0),max(b.lo[2]-z,z-b.hi[2],0))<12 and b.lo[1]<y+2 and b.hi[1]>y-4]
                if big:
                    seen.update(big);h=s.hp();f=s.watch(4,ready=lambda:s.hp()>h-1.5);s.say('  watched moving',big,'lasting surfaces on',f)
                    if f:continue
            if not path or len(path)<2 or info[1]<.8:
                if s.await_machine():continue
                # dead end: the world may change (doors, machines, scenes), so wait a little, use things, then go over the area again
                idle+=1;h=s.hp();f=s.watch(ready=lambda:s.hp()>h-1.5);s.say('  nothing new in reach, dead end',idle,'watched: lasting surfaces on',f)
                if idle%4==1 and not s.moves():s.unlock();continue
                if idle%4==2:s.tap('triangle',.15);time.sleep(1.2)
                if idle%4==3:s.trail=[s.pos()];seen.clear();pushed.clear();s.asked.clear();L.forget(.4);s.say('  going over the area again')
                if idle>40:return False
                continue
            q=s.pos();r,b=s.follow(path)
            held=held+1 if r is None and math.dist(q,s.pos())<.12 else 0
            if held>=3:held=0;L.forget(.1);s.unlock()
            if r is False:s.fallen(b,path[0])
        return False
def main():
    a=argparse.ArgumentParser(description=__doc__);a.add_argument('run',help='directory of the running build (program, control.txt, frames/)')
    a.add_argument('--trigger',required=True,help='the ANYPS3_FRAME_TRIGGER file of the game');a.add_argument('--out',required=True,help='new directory for the log and the pictures')
    a.add_argument('--memory',help='file with the experience of earlier runs; it is read and updated');a.add_argument('--seconds',type=float,default=3600);o=a.parse_args();b=Brain(o.run,o.trigger,o.out,o.memory);b.gallery();r=False
    try:r=b.run(o.seconds);b.say('RESULT','level completed' if r else 'not completed','deaths',b.deaths)
    except (OSError,struct.error):
        if b.alive_game():raise
        b.say('RESULT','the game ended by itself, see its stderr; deaths',b.deaths)
    finally:b.alive=False;b.pad()
    return 0 if r else 1
if __name__=='__main__':raise SystemExit(main())
