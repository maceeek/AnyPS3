// Map and planner of the autonomous level bot (called through ctypes).
//  * begin()/tris()/finish(): collision triangles around the hero -> a grid of columns with floor heights and solid cells.
//  * plan(): Dijkstra over standable cells with walk edges and jump edges (reach envelope of the hero, free flight path).
// Coordinates are game metres, y up. Nothing here knows a room, a route or an object of the level.
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define C 0.25f                      // cell size x,z
#define H 0.125f                     // cell size y
#define W 320                        // columns per side (80 m)
#define K 8                          // floors per column
#define B 192                        // solid cells per column (24 m)
#define LOW 10.f                     // the map starts this far below the hero
enum {FIXED,OBJECT,SMALL,MOVING,LASTING};    // SMALL: can be hit or pushed, passable at a cost; MOVING: comes and goes; LASTING: stays although its body moves
typedef struct {float y,bad;uint8_t kind,visited;int8_t stand,rim;} Floor;
typedef struct {uint64_t hard[B/64],soft[B/64];Floor f[K];int n;} Col;
static Col G[W*W];static float ox,oy,oz;
typedef struct {float x,y,z,bad;int visited,r;} Mark;static Mark*mk_;static int nm,mc;
static inline int I(float v,float s){return (int)floorf(v/s);}
static inline Col*col(int x,int z){return x<0||z<0||x>=W||z>=W?0:G+z*W+x;}
static inline float cx(int x){return ox+(x+.5f)*C;}static inline float cz(int z){return oz+(z+.5f)*C;}
void begin(float x,float y,float z){memset(G,0,sizeof G);ox=floorf(x/C)*C-W/2*C;oz=floorf(z/C)*C-W/2*C;oy=floorf(y/H)*H-LOW;}
static void solid(float x,float y,float z,int kind){Col*c=col(I(x-ox,C),I(z-oz,C));int k=I(y-oy,H);if(!c||k<0||k>=B)return;(kind==SMALL?c->soft:c->hard)[k/64]|=1ull<<(k%64);}
static void add_floor(int x,int z,float y,int kind){Col*c=col(x,z);if(!c||y<oy||y>oy+B*H-1)return;
 for(int i=0;i<c->n;i++)if(fabsf(c->f[i].y-y)<.1f){if(y>c->f[i].y){c->f[i].y=y;c->f[i].kind=kind;}return;}
 if(c->n<K){Floor*f=c->f+c->n++;f->y=y;f->kind=kind;}}
void tris(const float*t,int n,int kind){const float bx1=ox+W*C,bz1=oz+W*C,by1=oy+B*H;for(int i=0;i<n;i++,t+=9){
  float lx=fminf(t[0],fminf(t[3],t[6])),hx=fmaxf(t[0],fmaxf(t[3],t[6])),lz=fminf(t[2],fminf(t[5],t[8])),hz=fmaxf(t[2],fmaxf(t[5],t[8]));if(hx<ox||lx>bx1||hz<oz||lz>bz1)continue;
  if(fmaxf(t[1],fmaxf(t[4],t[7]))<oy||fminf(t[1],fminf(t[4],t[7]))>by1)continue;
  float ux=t[3]-t[0],uy=t[4]-t[1],uz=t[5]-t[2],vx=t[6]-t[0],vy=t[7]-t[1],vz=t[8]-t[2],nx=uy*vz-uz*vy,ny=uz*vx-ux*vz,nz=ux*vy-uy*vx,l=sqrtf(nx*nx+ny*ny+nz*nz);if(l<1e-8f)continue;
  if(fabsf(ny)/l>.7f){ // exact height at the cell centres; an underside is only an obstacle
   int x0=I(fmaxf(lx,ox)-ox,C),x1=I(fminf(hx,bx1)-ox,C),z0=I(fmaxf(lz,oz)-oz,C),z1=I(fminf(hz,bz1)-oz,C);float d=ux*vz-uz*vx;
   for(int x=x0;x<=x1;x++)for(int z=z0;z<=z1;z++){float px=cx(x)-t[0],pz=cz(z)-t[2],a=(px*vz-pz*vx)/d,b=(ux*pz-uz*px)/d;if(a<-1e-4f||b<-1e-4f||a+b>1.0001f)continue;
     float y=t[1]+a*uy+b*vy;solid(cx(x),y-(ny>0?.06f:0),cz(z),kind);if(ny>0)add_floor(x,z,y,kind);}
  }else{int nu=(int)(sqrtf(ux*ux+uy*uy+uz*uz)/.12f)+1,nv=(int)(sqrtf(vx*vx+vy*vy+vz*vz)/.12f)+1;if(nu>600)nu=600;if(nv>600)nv=600;
   for(int a=0;a<=nu;a++)for(int b=0;b<=nv;b++){float p=(float)a/nu,q=(float)b/nv;if(p+q>1.0001f)break;solid(t[0]+p*ux+q*vx,t[1]+p*uy+q*vy,t[2]+p*uz+q*vz,kind);}}}}
// surfaces of a moving body that stay although the body moves (rim of a turning wheel, a slowly bobbing platform):
// watch_begin(), then watch(triangles) for every snapshot, then watch_end() returns the cells present in at least `part` of them.
typedef struct {float y[4],s[4];uint16_t n[4],last[4];} Seen;static Seen*seen;static int snaps;static float wx,wz;
void watch_begin(float x,float z){if(!seen)seen=malloc(sizeof*seen*W*W);memset(seen,0,sizeof*seen*W*W);snaps=0;wx=floorf(x/C)*C-W/2*C;wz=floorf(z/C)*C-W/2*C;}
void watch(const float*t,int n){snaps++;for(int i=0;i<n;i++,t+=9){float ux=t[3]-t[0],uy=t[4]-t[1],uz=t[5]-t[2],vx=t[6]-t[0],vy=t[7]-t[1],vz=t[8]-t[2],nx=uy*vz-uz*vy,ny=uz*vx-ux*vz,nz=ux*vy-uy*vx,l=sqrtf(nx*nx+ny*ny+nz*nz);if(l<1e-8f||ny/l<.7f)continue;
  float lx=fminf(t[0],fminf(t[3],t[6])),hx=fmaxf(t[0],fmaxf(t[3],t[6])),lz=fminf(t[2],fminf(t[5],t[8])),hz=fmaxf(t[2],fmaxf(t[5],t[8])),d=ux*vz-uz*vx;
  for(int x=I(lx-wx,C);x<=I(hx-wx,C);x++)for(int z=I(lz-wz,C);z<=I(hz-wz,C);z++){if(x<0||z<0||x>=W||z>=W)continue;float px=wx+(x+.5f)*C-t[0],pz=wz+(z+.5f)*C-t[2],a=(px*vz-pz*vx)/d,b=(ux*pz-uz*px)/d;if(a<-1e-4f||b<-1e-4f||a+b>1.0001f)continue;
   float y=t[1]+a*uy+b*vy;Seen*c=seen+z*W+x;for(int k=0;k<4;k++){if(!c->n[k]){c->n[k]=1;c->y[k]=c->s[k]=y;c->last[k]=snaps;break;}if(fabsf(c->y[k]-y)<.4f){if(c->last[k]!=snaps){c->n[k]++;c->last[k]=snaps;c->s[k]+=y;}break;}}}}}
int watch_end(float part,float*out,int max){int m=0;for(int i=0;i<W*W&&m<max;i++)for(int k=0;k<4;k++){Seen*c=seen+i;if(c->n[k]>=2&&c->n[k]>=part*snaps&&m<max){out[m*3]=wx+(i%W+.5f)*C;out[m*3+1]=c->s[k]/c->n[k];out[m*3+2]=wz+(i/W+.5f)*C;m++;}}return m;}
void cells(const float*p,int n,int kind){for(int i=0;i<n;i++,p+=3){int x=I(p[0]-ox,C),z=I(p[2]-oz,C);add_floor(x,z,p[1],kind);solid(p[0],p[1]-.06f,p[2],kind);}}
static Floor*floor_at(int x,int z,float y,float lo,float hi){Col*c=col(x,z);if(!c)return 0;Floor*r=0;float e=1e9f;for(int i=0;i<c->n;i++){float d=c->f[i].y-y;if(d>=lo&&d<=hi&&fabsf(d)<e){e=fabsf(d);r=c->f+i;}}return r;}
// 0 free, 1 only small objects, 2 fixed obstacle between the heights a and b
static int blocked(int x,int z,float a,float b){Col*c=col(x,z);if(!c)return 2;int r=0,k0=I(a-oy,H),k1=I(b-oy,H);if(k0<0)k0=0;if(k1>=B)k1=B-1;for(int k=k0;k<=k1;k++){uint64_t m=1ull<<(k%64);if(c->hard[k/64]&m)return 2;if(c->soft[k/64]&m)r=1;}return r;}
static int support(int x,int z,float y,int r){int n=0;for(int a=-r;a<=r;a++)for(int b=-r;b<=r;b++)n+=floor_at(x+a,z+b,y,-.3f,.3f)!=0;return n;}
// 1 free, 2 small objects in the way, 3 tight (pipes, along walls: only the middle is free), 0 no
static int stands(int x,int z,Floor*f){if(!f->stand){int s=1,n=support(x,z,f->y,1);if(n<4)s=-1;else{for(int a=-1;a<=1;a++)for(int b=-1;b<=1;b++){int o=blocked(x+a,z+b,f->y+.45f,f->y+1.1f);if(o==2)s=3;else if(o&&s==1)s=2;}
  if(n<6)s=3;if(s==3){int c=blocked(x,z,f->y+.3f,f->y+1.f);if(c==2)s=-1;}}f->stand=s;}return f->stand>0?f->stand:0;}
// how much floor is around: 1 plenty, 2 an edge is near, 3 at an edge or a gap
static int rim(int x,int z,Floor*f){if(!f->rim)f->rim=support(x,z,f->y,1)<9?3:support(x,z,f->y,2)<25?2:1;return f->rim;}
int edge(float x,float y,float z){int X=I(x-ox,C),Z=I(z-oz,C);Floor*f=floor_at(X,Z,y,-.5f,.5f);return f?rim(X,Z,f):0;}
// experience, kept across rebuilds: visited places and places where something went wrong
static void apply(const Mark*m){for(int a=-m->r;a<=m->r;a++)for(int b=-m->r;b<=m->r;b++){Floor*f=floor_at(I(m->x-ox,C)+a,I(m->z-oz,C)+b,m->y,-.5f,.5f);if(!f)continue;if(m->visited)f->visited=1;f->bad=fmaxf(0,f->bad+m->bad);}}
void mark(float x,float y,float z,int visited,float bad,int r){if(nm==mc){mc=mc?mc*2:4096;mk_=realloc(mk_,mc*sizeof*mk_);}Mark m={x,y,z,bad,visited,r};mk_[nm++]=m;apply(&m);}
typedef struct {float x,y,z,r;} Kill;static Kill kills[256];static int nk;
void deadly(float x,float y,float z){if(nk<256)kills[nk++]=(Kill){x,y,z,60};}
// the hero stands safely at a place: a deadly depth above it does not reach that far
void safe(float x,float y,float z){for(int i=0;i<nk;i++)if(y<kills[i].y+.3f){float d=hypotf(x-kills[i].x,z-kills[i].z)*.7f;if(d<kills[i].r)kills[i].r=d;}}
// the same depth twice at different places is a liquid or a floor of death: it counts far around
static int kills_at(float x,float y,float z){for(int i=0;i<nk;i++)if(y<kills[i].y+.2f){float d=hypotf(x-kills[i].x,z-kills[i].z);if(d<fminf(18,kills[i].r))return 1;if(d<kills[i].r)for(int j=0;j<nk;j++)if(fabsf(kills[j].y-kills[i].y)<.3f&&hypotf(kills[j].x-kills[i].x,kills[j].z-kills[i].z)>4)return 1;}return 0;}
// places where walking was blocked although the map shows a way
static struct {float x,y,z;} bars[512];static int nb;
void barrier(float x,float y,float z){if(nb<512){bars[nb].x=x;bars[nb].y=y;bars[nb++].z=z;}}
void finish(void){for(int i=0;i<nm;i++)apply(mk_+i);
 for(int i=0;i<nb;i++)for(int a=-1;a<=1;a++)for(int b=-1;b<=1;b++)if(!a||!b)for(float h=.4f;h<1.2f;h+=H)solid(bars[i].x+a*C,bars[i].y+h,bars[i].z+b*C,FIXED);
 if(nk)for(int i=0;i<W*W;i++)for(int k=0;k<G[i].n;k++)if(!G[i].f[k].visited&&kills_at(cx(i%W),G[i].f[k].y,cz(i/W)))G[i].f[k].stand=-1;}
void forget(float f){int k=0;nb=0;for(int i=0;i<nm;i++){mk_[i].bad*=f;if(mk_[i].visited||fabsf(mk_[i].bad)>.1f)mk_[k++]=mk_[i];}nm=k;}
// where the hero stands although no floor is known (thin frames): make it standable
void here(float x,float y,float z){int X=I(x-ox,C),Z=I(z-oz,C);if(!floor_at(X,Z,y,-.5f,.4f))add_floor(X,Z,y,OBJECT);}
typedef struct {float c;int i;} HN;static HN*heap;static int hn,hc;
static void push(float c,int v){if(hn+2>=hc){hc=hc?hc*2:65536;heap=realloc(heap,sizeof*heap*hc);}int i=++hn;while(i>1&&heap[i/2].c>c){heap[i]=heap[i/2];i/=2;}heap[i].c=c;heap[i].i=v;}
static HN pop(void){HN r=heap[1],l=heap[hn--];int i=1;for(;;){int c=i*2;if(c>hn)break;if(c<hn&&heap[c+1].c<heap[c].c)c++;if(heap[c].c>=l.c)break;heap[i]=heap[c];i=c;}heap[i]=l;return r;}
static float cost_[W*W*K];static int prev_[W*W*K];static uint8_t jump_[W*W*K];
// reach with up to three boosts, from measured flights: up to about 3.2 m higher, 10.7 m far on the same height
static float reach(float dy){if(dy>3.1f)return 0;if(dy>1.5f)return 9.6f-(dy-1.5f)*3.2f;if(dy>0)return 10.2f-dy*.4f;return 10.2f+fminf(3.f,-dy*.5f);}
static int air(float x0,float y0,float z0,float x1,float y1,float z1){float d=hypotf(x1-x0,z1-z0),apex=fmaxf(y0,y1)+(d<3?1.f:d<6.5f?1.8f:2.7f),sx=-(z1-z0)/d*.25f,sz=(x1-x0)/d*.25f;int n=(int)(d/.2f)+1;float above=y0;
 for(int i=0;i<=n;i++){float t=(float)i/n,s=d*t,e=d-s,y=y0+(apex-y0)*fminf(1,s/fmaxf(.6f,fminf(d*.45f,3.f)));y=fminf(y,y1+.35f+e*1.6f);y=fmaxf(y,fminf(y0,y1));float lo=s<.4f?.5f:.15f;
  for(int k=-1;k<=1;k++)if(blocked(I(x0+(x1-x0)*t+sx*k-ox,C),I(z0+(z1-z0)*t+sz*k-oz,C),y+lo,fmaxf(y,above)+1.05f)==2)return 0;above=y;} // the whole way down counts
 return !blocked(I(x1-ox,C),I(z1-oz,C),y1+.3f,above+1.05f);}
// a straight walk of up to 1.1 m between two cells with floor all the way
static int straight(int i,int j){int x0=i/K%W,z0=i/K/W,x1=j/K%W,z1=j/K/W,n=2*(abs(x1-x0)>abs(z1-z0)?abs(x1-x0):abs(z1-z0));if(hypotf(x1-x0,z1-z0)*C>1.1f)return 0;float a=G[i/K].f[i%K].y,b=G[j/K].f[j%K].y;
 for(int k=1;k<n;k++){float t=(float)k/n,y=a+(b-a)*t;int x=(int)lroundf(x0+(x1-x0)*t),z=(int)lroundf(z0+(z1-z0)*t);Floor*f=floor_at(x,z,y,-.35f,.35f);if(!f||!stands(x,z,f))return 0;}return 1;}
// the goal chosen last keeps an advantage, so that the hero finishes looking at a place before turning to the next
static float kx,ky,kz,kb;void keep(float x,float y,float z,float bonus){kx=x;ky=y;kz=z;kb=bonus;}
// something as high as the hero in the way (not a kerb, which can be stepped over)
int wall(float x,float y,float z){return blocked(I(x-ox,C),I(z-oz,C),y+.7f,y+1.f)==2;}
// way points (x,y,z,jump,kind) to the best goal. mode 0: explore = far from every place in far_; mode 1: nearest to goal. info: reached cells, score, cost
int plan(const float*hero,const float*far_,int nfar,int mode,const float*goal,float*out,int maxn,float*info){
 for(int i=0;i<W*W*K;i++)cost_[i]=1e9f;hn=0;int hx=I(hero[0]-ox,C),hz=I(hero[2]-oz,C),starts=0;info[0]=info[1]=info[2]=0;
 for(int r=0;r<=3&&!starts;r++)for(int a=-r;a<=r;a++)for(int b=-r;b<=r;b++){if(abs(a)!=r&&abs(b)!=r)continue;Floor*f=floor_at(hx+a,hz+b,hero[1],-.6f,.4f);int wall=0;for(int k=1;k<=r*2;k++)if(blocked(hx+(int)lroundf(a*k/(2.f*r)),hz+(int)lroundf(b*k/(2.f*r)),hero[1]+.5f,hero[1]+1.f)==2)wall=1;if(f&&!wall){int i=((hz+b)*W+hx+a)*K+(f-G[(hz+b)*W+hx+a].f);cost_[i]=r*C;prev_[i]=-1;jump_[i]=0;push(cost_[i],i);starts++;}}
 int reached=0,bi=-1;float best=-1e9f,extra=0;
 while(hn){HN q=pop();int i=q.i;if(q.c>cost_[i])continue;int ci=i/K,x=ci%W,z=ci/W;Floor*f=G[ci].f+i%K;float y=f->y,X=cx(x),Z=cz(z);reached++;
  {float s,k0=0;if(mode==1)s=-hypotf(X-goal[0],Z-goal[2])-2*fabsf(y-goal[1]);else{float nd=30;for(int k=0;k<nfar;k++){float e=hypotf(X-far_[k*3],Z-far_[k*3+2])+2.f*fabsf(y-far_[k*3+1]);if(e<nd)nd=e;}s=nd<1.6f?-50:nd-.3f*q.c;if(kb>0&&hypotf(X-kx,Z-kz)<3&&fabsf(y-ky)<1)k0=kb;}
   s-=f->bad*6+(rim(x,z,f)==3?1.5f:0);{int t=s+k0>best?stands(x,z,f):0;if(t&&s>0)s*=(t==3?.7f:1)*(.5f+support(x,z,y,3)/98.f);if(t&&s+k0>best){best=s+k0;extra=k0;bi=i;info[2]=q.c;}}}
  int edge=0;
  for(int a=-1;a<=1;a++)for(int b=-1;b<=1;b++)if(a||b){Floor*g=floor_at(x+a,z+b,y,-.55f,.6f);if(!g||g->kind==MOVING&&f->kind!=MOVING){edge=1;continue;}int s=stands(x+a,z+b,g);if(s==3)edge=1;if(!s){edge=1;if(q.c>.8f||blocked(x+a,z+b,g->y+.4f,g->y+1.f)==2)continue;s=1;}
   if(a&&b&&blocked(x+a,z,y+.45f,y+1.f)==2&&blocked(x,z+b,y+.45f,y+1.f)==2){edge=1;continue;} // a slanting wall touches only at the corners of the cells
   int e=rim(x+a,z+b,g);
   int j=((z+b)*W+x+a)*K+(g-G[(z+b)*W+x+a].f);float dy=g->y-y,c=q.c+(a&&b?1.414f:1)*C*(1+g->bad+(s==2?5:s==3?1.5f:0)+(e==3?1.2f:e==2?.3f:0))+(fabsf(dy)>.32f?.8f:0);if(c<cost_[j]){cost_[j]=c;prev_[j]=i;jump_[j]=fabsf(dy)>.32f;push(c,j);}}
  if(!edge||((x^z)&1))continue;
  const int R=(int)(11.5f/C);for(int a=-R;a<=R;a+=2)for(int b=-R;b<=R;b+=2){Col*cc=col(x+a,z+b);if(!cc||!cc->n)continue;float d=hypotf(a,b)*C;if(d<.7f||d>11.5f)continue;float base=q.c+2.5f+d*1.3f+(d>8?(d-8)*2:0)+f->bad*4;
   for(int k=0;k<cc->n;k++){Floor*g=cc->f+k;float dy=g->y-y;if(dy<-6||d>reach(dy)||(d<1.5f&&fabsf(dy)<.4f))continue;int j=((z+b)*W+x+a)*K+k;float c=base+fmaxf(0,dy)*1.5f+fmaxf(0,-dy-2)*8+g->bad*4+(g->kind==MOVING?2:0);
    if(c>=cost_[j])continue;int t=stands(x+a,z+b,g);if(!t||(d>2.2f&&(t==3||support(x+a,z+b,g->y,2)<15))||!air(X,y,Z,cx(x+a),g->y,cz(z+b)))continue;cost_[j]=c;prev_[j]=i;jump_[j]=1;push(c,j);}}}
 info[0]=reached;info[1]=best-extra; // the advantage decides between goals, it is not news
 if(bi<0)return 0;
 static int path[1<<16];int n=0,m=0;for(int i=bi;i>=0&&n<(1<<16);i=prev_[i])path[n++]=i;
 int last=-1;for(int k=n-1;k>=0&&m<maxn;k--){int i=path[k];if(!(k==0||k==n-1||jump_[i]||(k>0&&jump_[path[k-1]])||!straight(last,path[k-1])))continue;last=i;Floor*f=G[i/K].f+i%K;float*o=out+m++*5;o[0]=cx(i/K%W);o[1]=f->y;o[2]=cz(i/K/W);o[3]=jump_[i];o[4]=f->kind;}
 return m;}
int surface(float x,float z,float y,float lo,float hi,float*t){Floor*f=floor_at(I(x-ox,C),I(z-oz,C),y,lo,hi);if(!f)return 0;*t=f->y;return 1+f->kind;}
// top-down picture for people: floors by height (green), visited (yellow), objects (blue), walls (purple); returns the side length
int topview(float y0,float y1,uint8_t*img){memset(img,0,W*W*3);for(int i=0;i<W*W;i++){Col*c=G+i;uint8_t*p=img+i*3;Floor*b=0;for(int k=0;k<c->n;k++)if(c->f[k].y>=y0&&c->f[k].y<=y1&&(!b||c->f[k].y>b->y))b=c->f+k;
  if(b){float f=(b->y-y0)/(y1-y0);p[0]=b->bad>.4f?255:b->visited?200:40;p[1]=60+195*f;p[2]=b->kind>=MOVING?255:b->kind==SMALL?160:40;}else if(blocked(i%W,i/W,y0+4,y1)==2)p[0]=p[2]=80;}return W;}
// diagnosis: floor height, support count, standability and the first blocked height at a place
void probe(float x,float y,float z,float*o){int X=I(x-ox,C),Z=I(z-oz,C);Floor*f=floor_at(X,Z,y,-1.5f,1.5f);o[0]=f?f->y:-99;o[1]=f?support(X,Z,f->y,1):0;o[2]=f?stands(X,Z,f):-9;o[3]=99;for(float h=.2f,b=f?f->y:y;h<3;h+=H)if(blocked(X,Z,b+h,b+h)){o[3]=h;break;}o[4]=f?f->kind:0;}
