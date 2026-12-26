const {sin,cos,hypot,PI,atan2}=Math
export const tau=2*PI
export const unit=x=>Math.min(1,Math.max(0,x))
﻿/*
 * All coefficients participate in every outline. Each circular seed coordinate
 * is a translated 32-bit fraction modulo one. Its chord length d gives
 * a regularized inverse-square-root amplitude, with a long continuum of
 * intermediate values. No winner, shape index or shape-dependent path.
 */
export function contour(seed) {
  const v=seed.match(/..../g).map(h=>(parseInt(h,16)+.5)/65536)
  const amp=(j,k,c)=>{
    const x=v[j]+v[k]/65536+v[14]+(j-8)*v[15]
    const d=Math.sin(Math.PI*x)/Math.PI
    return c/Math.sqrt(c*c+Math.sqrt(d*d+1e-20))
  }
  const p=amp(8,9,.0082),b=amp(9,10,.0068),c=amp(10,11,.0068)
  const d=amp(11,12,.0068),e=amp(12,13,.0068)
  const [a3,a4,a5,a6]=[13,14,15,6].map(i=>tau*v[i])
  return {
    tilt:(v[13]-.5)*.32,core:.279+.045*v[6],
    aspect:.91+.11*v[7]+p*(-.08+.38*v[14]),
    lift:p*(.22+.13*v[15]),slant:p*(v[4]-.5)*.206,
    inward:p*(.85+.61*v[5]),outward:p*(.33+.34*v[9]),
    neck:1+2.4*v[11],lip:3+8*v[10],foot:1.6+3.2*v[12],
    a3,b3:b*(.20+.10*v[7]),a4,b4:c*(.24+.11*v[15]),
    a5,b5:d*(.23+.13*v[4]),a6,b6:e*(.20+.12*v[14]),
    warp:.19*(v[5]-.5),edge:.62+.47*v[8]
  }
}

export function radius(g,t) {
  const a=t+tau/4-g.tilt,x=Math.cos(a),y=Math.sin(a)
  // Opposing curvature terms use chord length in the local polar frame.
  const u=1-x,v=1+x
  const axis=g.lift*x+g.slant*2*x*y
    -g.inward/(1+g.neck*Math.sqrt(2*u+.0001)+g.lip*u)
    +g.outward/(1+g.foot*Math.sqrt(2*v+.0004)+2*v)
  const q=a+g.warp*2*x*y
  const f=g.b3*Math.cos(3*q+g.a3)+g.b4*Math.cos(4*q+g.a4)
          +g.b5*Math.cos(5*q+g.a5)+g.b6*Math.cos(6*q+g.a6)
  const h=axis+f+g.edge*f*f
  // Smooth radial bound stays positive, even with all modes aligned.
  return g.core*(1+h/Math.sqrt(1+1.6*h*h))/Math.sqrt(x*x+y*y/(g.aspect*g.aspect))
}

const circleMoments=Array.from({length:64},(_,i)=>{
  const a=tau*i/64
  return Array.from({length:7},(_,k)=>[Math.cos(k*a),Math.sin(k*a)])
})
export function describe(g) {
  // Measure only the screen-space contour. Discard scale and the ellipse
  // mode. No coefficient, identifier or label is fed back to radius().
  let mean=0,power=0,left=0,right=0,tip=0,cleft=Infinity
  const C=[0,0,0,0,0,0,0],S=[0,0,0,0,0,0,0]
  for(let i=0;i<64;i++){
    const r=radius(g,tau*(i/64-.25)),row=circleMoments[i],height=r*row[1][0]
    mean+=r
    power+=r*r
    for(let k=2;k<=6;k++){
      C[k]+=r*row[k][0]
      S[k]+=r*row[k][1]
    }
    if(i<=2||i>=62)cleft=Math.min(cleft,height)
    if(i>=3&&i<=13)right=Math.max(right,height)
    if(i>=51&&i<=61)left=Math.max(left,height)
    if(i>=29&&i<=35)tip=Math.max(tip,-height)
  }
  const norm=mean/64
  const residual=Math.sqrt(Math.max(0,2*(64*power/(mean*mean)-1)
    -4*(C[2]*C[2]+S[2]*S[2])/(mean*mean)))
  let lobes=3
  for(let k=4;k<=6;k++)if(C[k]*C[k]+S[k]*S[k]>C[lobes]*C[lobes]+S[lobes]*S[lobes])lobes=k
  // Refine both axial extrema to keep a tilted cusp between samples
  // from appearing shallower than the same cusp straight on.
  for(let i=-8;i<=8;i++)if(i%4){
    const a=tau*i/256
    cleft=Math.min(cleft,radius(g,a-tau/4)*Math.cos(a))
    tip=Math.max(tip,radius(g,a+tau/4)*Math.cos(a))
  }
  const notch=(Math.min(left,right)-cleft)/norm
  const narrow=Math.hypot(C[lobes],S[lobes])*2/mean
  const paired=notch>.15&&(lobes===3||narrow<.79*residual)
  const heart=paired&&notch>.275&&tip>.99*norm&&Math.abs(left-right)<.21*norm
  const strength=Math.max(residual/.15,notch/.229)
  const rare=strength>=1
  const label=heart?'爱心':!rare?'圆椭圆':paired?'双瓣':['','','','三叶','四芒','五星','六瓣'][lobes]
  return {rare,heart,label,m:unit(strength*.5)}
}





// The atlas supplies the dye. Growth along the actual boundary changes
// density and the relative uptake of each channel, independently of light.
export function withDrift(g,d){
  const drift=unit(d)
  return Object.freeze({...g,u:g.longitude,s:g.span*(1+1.38*drift),drift})
}
export function gene(seed){
  if(typeof seed!=='string'||!/^[0-9a-f]{64}$/.test(seed))throw TypeError('Invalid seed')
  const p=seed.match(/..../g).map(h=>parseInt(h,16)/65536)
  const g={...contour(seed),seed,longitude:p[0],v:p[1],turn:tau*p[2],span:.021+.031*p[3],
    phase:tau*p[13],curl:.34*(p[14]-.5), haze:p[4],grain:p[7], cut:p[8], mist:p[9], mineral:p[10],
    growth:p[11], stain:p[12], salt:parseInt(seed.slice(-8),16), bloom:p[15]}
  return withDrift({...g,...describe(g)},1/(1+((p[5]-.5)/.0125)**4))
}
function random2(i,j,s){
  let a=Math.imul(i,0x7feb352d)^Math.imul(j,0x846ca68b)^s
  a=Math.imul(a^(a>>>16),0x9e3779b1)
  return ((a^(a>>>13))>>>0)/4294967296
}
function value(t,n,s){
  const x=t*n,i=Math.floor(x),a=x-i,w=a*a*(3-2*a)
  const f=k=>random2((k%n+n)%n,n,s)
  return f(i)*(1-w)+f(i+1)*w
}
export function ray(g,t){
  const a=t+g.phase,q=a/tau+.018*sin(3*a+g.turn)+.008*sin(5*a)
  const wide=value(q,13,g.salt),slim=value(q,45,g.salt)
  const cut=value(q,105,g.salt),grain=value(q,211,g.salt)
  return {t,edge:radius(g,t),k:.041*sin(5*a)+.019*sin(9*a+g.turn),
    twist:g.curl+.028*sin(4*a),q,wide,slim,cut,grain,
    tip:.18+.34*g.growth+.19*wide+.093*(slim-.5)+.037*(cut-.5),
    tint:sin(2*a+.72*sin(3*a)+g.turn)}
}
export function uv(g,line,f){
  const theta=line.t+g.turn,a=theta+line.twist*f
  const r=(.22+line.k)*(1-f)+f, p=line.edge+(1-line.edge)*f
  const x=p*cos(theta),y=p*sin(theta)
  const cross=x+.11*sin(3*y+g.phase)
  const band=.76*sin(1.4*cross)+.10*sin(3.9*cross),d=g.drift
  return [g.u+g.s*((1-d)*r*cos(a)+d*band),
          g.v+g.s*((1-d)*r*sin(a)+d*(.39*y+.08*sin(2.4*x+g.phase)))]
}
function smoothGrowth(x){const a=unit(x);return a*a*(3-2*a)}
// Sparse embedded grains, not surface speculars. Each cell fades to zero
// before its border and indices wrap exactly after one turn.
function dust(a,f,s,n){
  const x=n*a,y=f*n/7,i=Math.floor(x),j=Math.floor(y)
  const key=random2((i%n+n)%n,j,s)
  const dx=x-i-.3-.4*random2((i%n+n)%n,j,s^93),dy=y-j-.3-.4*random2((i%n+n)%n,j,s^7)
  const r=unit(1-(dx*dx+dy*dy)*(11+12*key))
  return r*r*unit((key-.84)*8)
}
export function ink(tex,g,line,f,out,j=0){
  const [u,v]=uv(g,line,f),c=[0,0,0]
  read(tex,u,v,c)
  const {q,tip,wide,slim,grain,cut,tint}=line
  const strength=Math.max(...c)/255
  const silk=g.stain*g.stain
  const inner=1-smoothGrowth((f-tip+.04)/.09)
  const fan=q+.046*silk*sin(6*f+3*line.t+g.turn)+g.curl*f*.11
  const agate=value(fan,27,g.salt)
  const strata=sin((14+21*g.bloom)*f+7*agate+wide*3)
  const inclusion=1/(1+strata*strata*18)
  const radial=.66*slim+.57*cut+.39*grain-.81
  const seam=f-tip+.026*sin(18*f+g.turn+7*wide)
  const border=1/(1+seam*seam*1150)
  const forks=value(fan+.013*f*sin(4*f+wide*4),76,g.salt)
  const crystal=(.115+.51*g.grain)*(radial*(.55+.45*inner)+.41*(forks-.5))
  const facets=(.04+.51*g.cut)*(smoothGrowth(4*(slim-.36))-.5)*
    (1-smoothGrowth((f-.18-.66*cut)/.12))
  const deposit=(.03+1.22*g.mist*g.mist)*(dust(q,f,g.salt,106)+.71*dust(q+.17,f,g.salt^39,228))
  const extent=.53+.47*smoothGrowth(f/.22)-.7*smoothGrowth((f-.71-.12*g.mineral)/(.29-.12*g.mineral))
  const density=extent*(.78+.29*wide+(crystal+facets)*(1-.89*silk)+(.04+.28*g.growth)*border-.24*g.mist*g.mist
    +silk*(.78*agate-.52+.16*inclusion)+.22*(forks-.5))
  const opal=unit(deposit+border*(.01+.21*g.cut)+inclusion*(.01+.12*silk)*(.35+.65*wide)+
    (.13+.32*g.bloom)*smoothGrowth((grain+cut+slim-1.44)*1.1)*(.23+.77*inner)
    +.17*g.mist*smoothGrowth((forks+wide-1.04)*1.55))
  const shift=.28*(g.stain-.5)*(inner-.35)+.08*tint*g.mineral+.30*(g.haze-.5)*inner
  for(let k=0;k<3;k++){
    const pigment=c[k]+Math.abs(shift)*(c[(k+(shift<0?1:2))%3]-c[k])
    const deep=[13,11,14][k]
    const band=deep+(pigment-deep)*density
    // Pigmented facets reflect the local dye even in charcoal and umber.
    const mineral=56+.51*c[k]+.39*255*strength
    out[j+k]=band+(mineral-band)*opal
  }
}





// Bilinear toroidal texture reads, power-of-two atlas.
export function read(tex,u,v,out,j=0) {
  const n=tex.width, mask=n-1, a=tex.data
  const x=u*n,y=v*n,ix=Math.floor(x),iy=Math.floor(y),fx=x-ix,fy=y-iy
  const l=(ix&mask)*4,r=((ix+1)&mask)*4,top=(iy&mask)*n*4,bt=((iy+1)&mask)*n*4
  for (let c=0;c<3;c++) out[j+c]=(a[top+l+c]*(1-fx)+a[top+r+c]*fx)*(1-fy)
    +(a[bt+l+c]*(1-fx)+a[bt+r+c]*fx)*fy
}
function core(tex,g){
  const rgb=[0,0,0], c=[]
  for(let i=0;i<32;i++){
    ink(tex,g,ray(g,tau*i/32),.5,c)
    for(let k=0;k<3;k++)rgb[k]+=c[k]/32
  }
  return rgb.map((v,i)=>[10,9,14][i]+.103*v)
}
export function material(tex,g,n,scale=1) {
  const frame=new ImageData(n,n), data=frame.data, pupil=core(tex,g)
  const lines=Array.from({length:4096},(_,i)=>ray(g,tau*i/4096))
  for(let j=0;j<n;j++) for(let i=0;i<n;i++){
    const x=(2*i+1)/n-1,y=(2*j+1)/n-1,r=hypot(x,y)
    if(r>=1+1/n)continue
    const a=atan2(y,x),line=lines[Math.round(a*4096/tau)&4095],R=line.edge*scale
    const k=(j*n+i)*4,u=unit((r-R)*n*.46+.5),mix=u*u*(3-2*u)
    if(mix>0)ink(tex,g,line,unit((r-R)/(1-R)),data,k)
    for(let h=0;h<3;h++)data[k+h]=data[k+h]*mix+pupil[h]*(1-mix)
    data[k+3]=255*unit((1-r)*n/2+.5)
  }
  return frame
}

