// Pigment coordinates live on a torus. Dye concentration is independent of optics.
const tau=2*Math.PI, {sin,cos,floor}=Math
const unit=x=>Math.max(0,Math.min(1,x))
const smooth=x=>x*x*(3-2*x)
function hash(i,j){
  let x=Math.imul(i+273,0x9e3779b1)^Math.imul(j+77,0x27d4eb2d)
  x=Math.imul(x^(x>>>15),0x85ebca6b)
  return ((x^(x>>>16))>>>0)/4294967296
}
// Smooth periodic value lattice with an independent phase at each frequency.
function waves(u,v,n){
  const x=u*n,y=v*n,i=floor(x),j=floor(y)
  const a=smooth(x-i),b=smooth(y-j)
  const knot=(x,y)=>hash((x+n*2)%n+n,(y+2*n)%n-n)
  const row=y=>knot(i,y)*(1-a)+knot(i+1,y)*a
  return (1-b)*row(j)+b*row(j+1)-.5
}
// Three shears preserve uniform area on the torus. All sampling windows,
// including those crossing the seam, still read one shared pigment field.
const fract=x=>x-floor(x)
export function coordinates(u,v){
  const a=u+.124*sin(tau*v+.5)+.044*sin(2*tau*v-.8)+.012*sin(4*tau*v)
  const y=v+.098*sin(tau*a-.7)+.028*cos(3*tau*a+.33)
  const x=a+.074*sin(tau*y-.73)+.027*sin(3*tau*y+1.1)
  return [fract(x+.47),fract(y+.17)]
}
// Integrated Gaussian densities; invert once, then interpolate. The warm
// 80% of the sheet uses two overlapping peaks, with no cut at dark brown.
function quantiles(components,lo,hi){
  const n=2048,cdf=new Float64Array(n+1),lut=[],dx=(hi-lo)/n
  for(const [mass,mu,sigma] of components){
    const values=new Float64Array(n+1)
    for(let i=1;i<=n;i++){
      const x=lo+(i-.5)*dx
      values[i]=values[i-1]+Math.exp(-.5*((x-mu)/sigma)**2)
    }
    for(let i=1;i<=n;i++)cdf[i]+=mass*values[i]/values[n]
  }
  for(let i=0,j=1;i<=n;i++){
    const p=cdf[n]*i/n
    while(j<n&&cdf[j]<p)j++
    lut.push(lo+dx*(j-1+(p-cdf[j-1])/(cdf[j]-cdf[j-1])))
  }
  return t=>{
    const x=unit(t)*n,i=Math.min(n-1,floor(x))
    return lut[i]+(x-i)*(lut[i+1]-lut[i])
  }
}
const warmLight=quantiles([[.50,57,15],[.30,111,21]],24,163)
const normal=quantiles([[1,0,1]],-2.38,2.38)
const waveZ=t=>normal(2*Math.abs(fract(t)-.5))
const fade=(x,mid,w)=>smooth(unit(.5+.5*(x-mid)/w))
const blend=(a,b,f)=>a.map((c,i)=>c+f*(b[i]-c))

// Area coordinates describe the prior only. A window can span multiple
// regions. Soft transitions and mineral texture are applied before sampling.
export function pigment(u,v){
  u=fract(u);v=fract(v)
  const [x,y]=coordinates(u,v)
  // Put the cut of each local chart inside the other chart's opaque area.
  const p=fract(x+.1)-.1,q=fract(x+.60)+.40
  const w=2*Math.abs(p-.4)
  const warmArea=1-fade(w,.8,.054)
  const z=waveZ(y+.32*p+.054*sin(3*tau*p))
  const l=warmLight(w/.8)
  const warmth=fade(l,62,42)
  const copper=waveZ(2*y-.17+.34*p)
  const red=4+warmth*36+z*(5+7*warmth)
  const blue=5+warmth*30-6*copper+z*5
  const brown=[l+red,l-.36*red+.16*blue,l-blue]
  const across=waveZ(4*q+.17*sin(tau*y)+.24)
  const h=waveZ(y+.3*q)
  // Natural grey, olive, sea green and blue occupy 3/4 of the cool
  // ribbon. The remaining 1/4 grades through gemstone and precious tones.
  const m=18*across+9*h
  let river=blend([124,125,76],[61,121,98],fade(y,.18,.135))
  river=blend(river,[75,126,158],fade(y,.4,.14))
  river=blend(river,[103,115,135],fade(y,.626,.115))
  river=blend(river,[61,95,199],fade(y,.75,.04))
  river=blend(river,[141,76,187],fade(y,.81,.055))
  river=blend(river,[199,72,108],fade(y,.887,.059))
  const rare=blend([191,201,219],[242,176,53],fade(q,.90,.05))
  river=blend(river,rare,fade(y,.95,.021))
  // Periodic join at y=0, also for the variable silver/gold centre.
  river=blend(river,rare,1-fade(y,0,.021))
  river=blend(river,[124,125,76],fade(y,1,.021))
  const base=blend(brown,river.map(c=>c+m),1-warmArea)
  const a=u+.019*sin(2*tau*v)+.014*waves(u,v,9)
  const b=v+.025*cos(tau*u)+.017*waves(v,u,7)
  const field=waves(a,b,9), grain=waves(b,a,37), silk=waves(a,b,112)
  const vein=sin(14*field+3*grain+tau*(a+2*b))
  const facet=1/(1+144*vein*vein)
  const depth=1+.27*field+.145*grain+.075*silk+.083*(facet-.1)
  return base.map(c=>255*unit(c*depth/255))
}

export function makeAtlas(n=1024){
  const data=new Uint8ClampedArray(n*n*4)
  for(let y=0,p=0;y<n;y++)for(let x=0;x<n;x++){
    const c=pigment(x/n,y/n)
    data[p++]=c[0];data[p++]=c[1];data[p++]=c[2];data[p++]=255
  }
  return data
}

