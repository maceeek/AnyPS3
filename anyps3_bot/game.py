"""Connection to a running game: virtual pad file, frames on request, read-only guest memory, stick and camera."""
import math,os,struct,subprocess,time
from pathlib import Path
POS=0xe24070;CAM=0xefdcc0            # hero position z,y,x and camera direction x,y,z (BCES00511, big-endian floats)
BUT=dict(cross=0,circle=1,square=2,triangle=3,select=4,start=6,l3=7,r3=8,l1=9,r1=10,up=11,down=12,left=13,right=14)
class Game:
    def __init__(s,directory,trigger):
        s.d=Path(directory).resolve();s.trig=Path(trigger)
        s.pid=None
        for p in subprocess.run(['pgrep','-x','program'],capture_output=True,text=True).stdout.split():
            if os.readlink(f'/proc/{p}/exe')==str(s.d/'program'):s.pid=int(p)
        assert s.pid,'game not running'
        s.fd=os.open(f'/proc/{s.pid}/mem',os.O_RDONLY);s.base=None;s.find()
    def pad(s,buttons='',lx=0,ly=0,rx=0,ry=0,lt=-32768,rt=-32768):
        c=lambda v:max(-32768,min(32767,int(v)))
        held={b for b in buttons.split(',') if b};lt=32767 if 'l2' in held else lt;rt=32767 if 'r2' in held else rt      # the triggers are axes
        m=sum(1<<BUT[b] for b in held-{'l2','r2'})
        t=s.d/'control.txt.next';t.write_text(f'{m} {c(lx)} {c(ly)} {c(rx)} {c(ry)} {c(lt)} {c(rt)}\n');os.replace(t,s.d/'control.txt')
    def shot(s,out,width=960):
        f=s.d/'frames';num=lambda:max([int(n[6:12]) for n in os.listdir(f) if n.startswith('frame-')]+[0]);n=num();s.trig.touch()
        p=f/f'frame-{n+1:06d}.ppm'
        for _ in range(400):
            if p.exists() and p.stat().st_size>=2764800:break
            time.sleep(.01)
        subprocess.run(['magick',str(p),'-resize',str(width),'-quality','85',out],check=True);return p.name
    def maps(s):
        r=[]
        for l in open(f'/proc/{s.pid}/maps'):
            a=l.split();x,y=(int(v,16) for v in a[0].split('-'));r.append((x,y,a[1],a[5] if len(a)>5 else ''))
        return r
    def find(s):
        # the flat view: a 1 MiB table, then 4 GiB (+reserve) of contiguous mappings; check by the ELF header at 0x10000
        m=s.maps();i=0
        while i<len(m):
            j=i
            while j+1<len(m) and m[j+1][0]==m[j][1]:j+=1
            if m[j][1]-m[i][0]>=(1<<32)+(1<<20):
                for k in range(i,j+1):
                    b=m[k][0]+(1<<20)
                    if m[k][1]-m[k][0]>=1<<20 and m[k][2].startswith('rw') and not m[k][3]:
                        try:
                            if os.pread(s.fd,4,b+0x10000)==b'\x7fELF':
                                s.base=b;s.regions=[(x-b,y-b) for x,y,p,n in m[i:j+1] if 'anyps3-guest' in n and x>=b];return b
                        except OSError:pass
            i=j+1
        raise RuntimeError('flat view not found')
    def read(s,a,n):return os.pread(s.fd,n,s.base+a)
    def u32(s,a):return struct.unpack('>I',s.read(a,4))[0]
    def f32(s,a,n=1):
        v=struct.unpack(f'>{n}f',s.read(a,4*n));return v[0] if n==1 else v
    def alive(s):return os.path.exists(f'/proc/{s.pid}')
    def pos(s):z,y,x=s.f32(POS,3);return x,y,z
    def cam(s):x,y,z=s.f32(CAM,3);n=math.hypot(x,z) or 1;return x/n,z/n
    def stick(s,dx,dz,mag=1.0,buttons='',**k):
        n=math.hypot(dx,dz) or 1;dx/=n;dz/=n;fx,fz=s.cam()
        fwd=dx*fx+dz*fz;right=dx*fz-dz*fx
        s.pad(buttons,lx=32767*mag*right,ly=-32767*mag*fwd,**k)
    def tap(s,b,d=.12,**k):s.pad(b,**k);time.sleep(d);s.pad()
    def aim(s,x,y,z,buttons='l1',t=4,tol=.03):
        # closed loop on the camera direction with the right stick
        n=math.sqrt(x*x+y*y+z*z);yaw=math.atan2(x,z);pit=math.asin(y/n);t0=time.time();good=0
        while time.time()-t0<t:
            cx,cy,cz=s.f32(CAM,3);a=(yaw-math.atan2(cx,cz)+math.pi)%(2*math.pi)-math.pi;b=pit-math.asin(max(-1,min(1,cy)))
            if abs(a)<tol and abs(b)<tol:
                good+=1
                if good>5:break
            else:good=0
            f=lambda v:0 if abs(v)<tol*.7 else math.copysign(min(1,.3+abs(v)*1.2),v)
            s.pad(buttons,rx=32767*f(a),ry=-32767*f(b));time.sleep(.016)
        s.pad(buttons);return good>5
