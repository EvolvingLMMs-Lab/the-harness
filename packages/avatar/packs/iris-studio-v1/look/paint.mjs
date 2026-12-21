import {portrait} from './portrait.mjs'
import {material,radius,tau,unit} from './field.mjs'

export function canvas(w,h=w){
  const c=document.createElement('canvas')
  c.width=w;c.height=h;return c
}
export function raster(data){
  const c=canvas(data.width,data.height)
  c.getContext('2d').putImageData(data,0,0)
  return c
}
function oval(c,color,x,y,w,h=w,a=0){
  c.fillStyle=color;c.beginPath();c.ellipse(x,y,w,h,a,0,tau);c.fill()
}
function fill(c,color,path){
  c.fillStyle=color;c.fill(new Path2D(path))
}
function stops(g,...pairs){for(const [t,c] of pairs)g.addColorStop(t,c);return g}
const ease=x=>unit(x)**2*(3-2*unit(x))
const layers=new WeakMap(), aperture=new WeakMap()

// Keep the contour in the source frame, including the display's light adaptation.
// This lets us apply a soft transmission falloff just outside every pupil tip.
export function baseFor(tex,g,n,scale=1){
  const c=raster(material(tex,g,n,scale))
  aperture.set(c,{g,scale})
  return c
}
export function lit(base,style,small=false){
  if(style<2)return base
  const key=style*2+Number(small)
  if(!layers.has(base))layers.set(base,[])
  const cache=layers.get(base)
  if(cache[key])return cache[key]
  const n=base.width,c=canvas(n),ctx=c.getContext('2d')
  const image=base.getContext('2d').getImageData(0,0,n,n), px=image.data
  const screen=style===3, {g,scale=1}=aperture.get(base)||{}
  const edges=g?Float32Array.from({length:2048},(_,i)=>scale*radius(g,i*tau/2048)):null
  const centre=4*(Math.floor(n/2)*(n+1))
  // Keep the unlit core constant across both halves of the in-place pass.
  const well=Array.from(px.subarray(centre,centre+3),v=>v/255)
  const slant=g?.tilt||0
  const glint=.5+.5*Math.cos(g?.phase||0)
  for(let i=0;i<n*n;i++){
    const j=i*4
    if(!px[j+3])continue
    const x=((i%n)*2+1)/n-1,y=(2*Math.floor(i/n)+1)/n-1,r=Math.sqrt(x*x+y*y)
    const edge=edges?edges[Math.round(Math.atan2(y,x)*2048/tau)&2047]:.30
    const d=r-edge,core=1-ease((d+.004)/(screen?.021:.031))
    const y1=y+x*slant*.5
    const s=ease((y1+.46+.12*x*x)/1.20),depth=ease((d+.01)/(screen?.083:.16))
    const t=ease((r-.79)/.17)
    const rim=screen?1-.21*t-.76*ease((r-.875)/.125):1-.44*t-.48*ease((r-.929)/.028)
    // Broad caustic under a curved facet, with room for the dark limbal ring.
    const offset=x+.09-.18*glint
    const dome=ease((y1-.422-.69*offset*offset)/(screen?.043:.017))
    const beam=ease(1-1.12*offset*offset-5.2*(y1-.62)**2)
    const arc=beam*(.21+.79*dome)
    const hi=Math.max(px[j],px[j+1],px[j+2])/255
    const lo=Math.min(px[j],px[j+1],px[j+2])/255
    // Near-neutral facets transmit the actual channel ratios. A few codes
    // of difference in a silver crystal cannot imply a pure green dye.
    const moon=arc*(.42+.58*ease(hi/.78))
    const spread=hi-lo
    const weight=ease(spread/(.08+.54*hi))*(.23+.77*ease(hi/.78))
    const transmission=(.79+.09*s)/Math.max(.16,hi)
    const absorption=lo/(hi+.01)*(.32+.51*s)
    const power=screen?.75+.28*s:.20+.76*s
    const near=screen?.84+.16*depth:.88+.12*depth
    const inner=ease(1-7.35*(r-.32)**2)
    const contact=ease((d+.004)/.025)*ease((.055-d)/.062)
    const spark=(.54+.46*hi)*ease(1-7.5*offset*offset-66*(y1-.62)**2)
    for(let k=0;k<3;k++){
      const dye=px[j+k]/255
      const hue=(dye-lo)/Math.max(.05,spread)
      const diffuse=dye*transmission
      const tint=diffuse+weight*(absorption+(1-absorption)*hue-diffuse)
      const jewel=tint*(power+.64*(1-tint)*s)*near*(.51+.605*hi)
      const glass=dye*power*near*(screen?.965:1.03)
      let light=glass+weight*(jewel-glass)
      light+=(1-light)*((.18+.55*tint)*moon+(screen?.14:.22)*spark)
      light+=(1-light)*(tint*.19+.032)*(.73*inner+.27*contact)*(1-s)*(screen?.32:1)
      light=light*rim+(1-rim)*(.02+.04*tint)
      const pupil=well[k]*(.44+.78*ease((y+.36)/.7))+.013+.007*s
      px[j+k]=255*(light*(1-core)+core*pupil)
    }
  }
  ctx.putImageData(image,0,0)
  ctx.translate(n/2,n/2);ctx.scale(n/2,n/2)
  if(!screen){
    const x=-.58+glint*.11,y=-.24-.065*glint
    const glow=stops(ctx.createRadialGradient(x,y,0,x,y,.32),[0,'#ffffffa6'],[.5,'#ffffff47'],[1,'#ffffff00'])
    oval(ctx,glow,x,y,.32)
    oval(ctx,'#fff',x,y,small?.205:.177,small?.17:.135,-.22)
    oval(ctx,'#fff',.717,.335,.055,.07,-.77)
    if(!small){
      oval(ctx,'#ffffffe6',x+.19,y-.093,.03)
      oval(ctx,'#ffffffa8',.80,.242,.027)
      fill(ctx,'#ffffffa8','M-.42 .66 Q-.24 .76 -.122 .75 Q-.278 .802 -.42 .66')
      // Tiny refracted flecks follow the glass edge, away from the pupil.
      for(const side of [-1,1])for(let k=0;k<6;k++){
        const phase=(g?.phase||0)+k*3.81+side*1.43
        const a=(k-2.2)*.109+.036*Math.cos(phase),r=.67+.07*Math.sin(phase)
        const size=.013+.009*Math.cos(phase*1.7)
        oval(ctx,'#ffffff5f',side*r*Math.cos(a),r*Math.sin(a),size,size*1.31,a)
      }
    }
  }
  cache[key]=c;return c
}

// The common cubic is the white's clipping path and the inside edge of the
// brushed upper lid. Its apex is 42 of the iris's 246 units below its top.
function anime(ctx,disc,small,g){
  ctx.save();ctx.scale(1/400,1/400)
  const angle=.024+.070*Math.sin(g.phase)
  ctx.translate(200,200);ctx.rotate(angle);ctx.translate(-200,-200)
  const path=(col,d)=>fill(ctx,col,d)
  const upper='M27 202 C73 136 135 115 203 115 C263 115 316 142 339 173 Q348 185 343 202'
  const lower='Q191 332 116 301'
  const eye=new Path2D(upper+' Q324 276 262 306 '+lower+' Q46 272 27 202Z')
  ctx.save();ctx.clip(eye)
  ctx.fillStyle=stops(ctx.createLinearGradient(0,116,0,301),
    [0,'#aea8ba'],[.39,'#f6f4fc'],[.85,'#fffefc'],[1,'#fff9f5'])
  ctx.fillRect(0,0,400,400)
  path('#8f819030','M20 213 C100 110 251 106 354 218 V80 H20Z')
  const width=211+7*Math.cos(g.turn)
  ctx.drawImage(disc,191-width/2,73,width,246)
  ctx.restore()
  const lash=stops(ctx.createLinearGradient(25,185,374,158),
    [0,'#71525b'],[.19,'#302131'],[.58,'#191422'],[.84,'#251927'],[1,'#564351'])
  const arch=upper+' Q336 229 314 262 C355 223 375 182 356 154 C317 100 250 82 182 87 C108 92 60 138 27 202Z'
  // Narrow pearly edge keeps the silhouette readable on a dark card.
  ctx.save();ctx.translate(0,-2)
  path('#dac9d6a8',arch);ctx.restore()
  ctx.save();ctx.translate(0,1);path(lash,arch);ctx.restore()
  path(lash,arch)
  if(!small){
    path('#ae828075','M89 92 Q152 52 232 66 C161 60 126 74 89 92')
    path('#814f6177','M147 70 Q177 57 220 63 Q177 58 147 70')
    path(lash,'M290 111 Q316 119 337 109 Q318 121 307 120 M323 132 Q349 153 378 133 Q360 151 338 147')
    path('#422635','M24 191 Q61 130 120 106 Q62 134 24 191 M27 177 Q56 140 83 128 Q46 150 27 177')
    path('#b18f9f45','M75 137 C140 73 245 80 307 128 C242 91 154 77 75 137')
    path('#ca948681','M48 241 Q77 281 113 296 Q72 279 48 241')
    path(lash,'M262 306 Q191 329 116 301 Q191 343 262 306')
    path('#b899a5b8','M284 292 Q304 278 317 255 Q305 279 284 292')
    path('#fff','M218 312 Q236 308 248 304 Q237 310 218 312')
  }
  ctx.restore()
}

function oled(ctx,disc,gaze,small){
  ctx.save()
  ctx.translate(.5,.5);ctx.scale(.5,.5)
  const bezel=stops(ctx.createLinearGradient(-.58,-.78,.49,.88),[0,'#636777'],[.14,'#12161c'],
    [.45,'#020207'],[.86,'#151724'],[1,'#4b5261'])
  oval(ctx,bezel,0,0,.998)
  oval(ctx,'#020206',0,0,.982)
  ctx.beginPath();ctx.arc(0,0,.962,0,tau);ctx.clip()
  // Only the emitted field moves. The curved cover and its glancing light
  // remain in display coordinates, including at maximum deflection.
  const x=gaze[0]*.16,y=gaze[1]*.16
  ctx.drawImage(disc,x-.915,y-.915,1.83,1.83)
  const shade=stops(ctx.createRadialGradient(0,0,.82,0,0,.97),
    [0,'#01010900'],[.7,'#01020a8a'],[1,'#030306fa'])
  oval(ctx,shade,0,0,.97)
  if(!small){
    const sky=stops(ctx.createLinearGradient(-.34,-.94,-.12,-.54),
      [0,'#effbff59'],[.28,'#e3f4ff27'],[1,'#e3f4ff00'])
    fill(ctx,sky,'M-.97 -.15 Q-.32 -.93 .9 -.47 V-1 H-.97Z')
    const arc=stops(ctx.createLinearGradient(-.87,0,.37,0),[0,'#ffffff00'],[.34,'#f3f9ffa3'],[1,'#eef6ff00'])
    ctx.beginPath();ctx.arc(0,0,.928,3.51,5.21)
    ctx.lineWidth=.009;ctx.strokeStyle=arc;ctx.stroke()
    const bounce=stops(ctx.createLinearGradient(.22,.52,.71,.88),
      [0,'#c2e5ff00'],[.6,'#c2e5ff2a'],[1,'#c2e5ff00'])
    oval(ctx,bounce,0,0,.95)
    fill(ctx,bounce,'M.95 .17 Q.71 .56 .26 .86 Q.82 .74 .95 .17')
  }
  ctx.restore()
}
export function render(dest,g,base,style,variant=0,gaze=[0,0]){
  const n=dest.width,ctx=dest.getContext('2d')
  ctx.save();ctx.clearRect(0,0,n,n);ctx.scale(n,n)
  ctx.imageSmoothingQuality='high'
  if(style===1)portrait(ctx,base,g,variant,n)
  else if(style===2)anime(ctx,lit(base,style,n<48),n<48,g)
  else if(style===3)oled(ctx,lit(base,style,n<48),gaze,n<48)
  else ctx.drawImage(base,0,0,1,1)
  ctx.restore()
}
