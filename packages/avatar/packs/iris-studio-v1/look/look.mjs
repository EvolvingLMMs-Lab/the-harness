import {makeAtlas} from './atlas.mjs'
import {outfit,mountSvg,derive,collection} from './portrait.mjs'
import {gene,ray,uv,ink,tau,withDrift,radius} from './field.mjs'
import {raster,canvas,baseFor,render} from './paint.mjs'
import seeds,{scan,dailyKeys} from './seeds.mjs'

const initialSection=location.hash.slice(1)
const $=id=>document.getElementById(id)
const el=(name,t)=>{const e=document.createElement(name);if(t!==undefined)e.textContent=t;return e}
const hex=bytes=>Array.from(bytes,v=>v.toString(16).padStart(2,'0')).join('')
const newSeed=()=>hex(crypto.getRandomValues(new Uint8Array(32)))
const seq=['爱心','双瓣','三叶','四芒','五星','六瓣']
const hits=scan.hits.slice().sort((a,b)=>seq.indexOf(a.label)-seq.indexOf(b.label)||a.rank-b.rank)
const genes=[...seeds,...hits.map(h=>h.seed)].map(gene)
const everyday=seeds.map((_,i)=>i), rare=hits.map((_,i)=>i+seeds.length)
const key=i=>dailyKeys[i]??hits[i-seeds.length].pub
const label=i=>i<seeds.length?String(i+1).padStart(3,'0'):'R'+hits[i-seeds.length].rank
const lookup=token=>genes.findIndex((g,i)=>label(i)===token||String(i+1)===token&&i<seeds.length)
const tex=new ImageData(makeAtlas(),1024,1024), atlas=raster(tex), saved={}
const sizes=[24,34,128,256],cache=new Map(),edited=new Map()
let index=Math.max(0,lookup(location.hash.slice(1))),base,variant,gaze=[0,0],beanMode=new URLSearchParams(location.search).get('source')==='bean'
let size=128,rareSize=128,style=1,filter=0,rarity=0
const newVariant=i=>outfit(derive(genes[i].seed,beanMode?'mascot':'portrait'),beanMode)
const tag=i=>(beanMode?'B':'H')+i
const dressed=i=>edited.get(tag(i))??newVariant(i)
function source(i) {
  if(!cache.has(i))cache.set(i,baseFor(tex,genes[i],256))
  return cache.get(i)
}
function picture(i,mode,n,name){
  const c=canvas(n)
  c.className=name
  render(c,genes[i],source(i),mode,mode===1?dressed(i):0)
  return c
}
function silhouette(g,n){
  const c=canvas(n),ctx=c.getContext('2d')
  c.className='trace'
  const samples=Array.from({length:512},(_,i)=>radius(g,tau*i/512))
  const factor=n*.46/Math.max(...samples)
  ctx.fillStyle=document.documentElement.dataset.theme==='dark'?'#ebe6fb':'#2b243c'
  ctx.beginPath()
  samples.forEach((r,i)=>ctx.lineTo(n/2+factor*r*Math.cos(tau*i/512),n/2+factor*r*Math.sin(tau*i/512)))
  ctx.fill()
  return c
}
function selected(){
  for(const x of document.querySelectorAll('[data-idx]'))x.setAttribute('aria-current',Number(x.dataset.idx)===index)
}
function dailyCard(i){
  const b=el('button'),g=genes[i]
  b.className='sample';b.dataset.style=style
  b.append(picture(i,style,size,'daily'),el('span',label(i)+(g.drift>=.5?' ◇':'')))
  b.onclick=()=>select(i,true)
  return b
}
function rareCard(i){
  const cell=el('div'),btn=el('button'),cap=el('div'),pair=el('div'),g=genes[i],details=el('details')
  cell.className='specimen';cap.className='row';pair.className='pair'
  cap.append(el('strong',g.heart?'精品爱心':g.label),el('code',label(i)))
  pair.append(picture(i,0,rareSize,'disc'),picture(i,1,rareSize,'head'),silhouette(g,Math.max(24,Math.round(rareSize*.52))))
  btn.append(cap,pair);btn.onclick=()=>select(i,true)
  details.append(el('summary','公钥 · '+key(i).slice(0,10)+'…'),el('code',key(i)))
  cell.append(btn,details)
  return cell
}
// Yield between batches, and retire all outstanding work from a previous view.
function gallery(root,list,tile,make){
  const job=String(Number(root.dataset.job||0)+1)
  root.dataset.job=job;root.dataset.ready='false';root.replaceChildren()
  root.style.setProperty(root.id==='wall'?'--tile':'--spec',tile+'px')
  // Reserve the final geometry. Following the cabinet link while loading
  // should not send the visitor back into the growing daily grid.
  const slots=list.map(()=>{
    const s=el('div')
    s.className='loading'
    s.style.height=(root.id==='wall'?size+41:rareSize+88)+'px'
    return s
  })
  root.append(...slots)
  let j=0
  function frame(){
    if(root.dataset.job!==job)return
    const end=performance.now()+22
    while(j<list.length){
      const i=list[j++],card=make(i)
      card.dataset.idx=i
      card.setAttribute('aria-current',i===index)
      slots[j-1].replaceWith(card)
      if(performance.now()>end)break
    }
    if(j<list.length||root.querySelector('[data-ready="false"]'))requestAnimationFrame(frame)
    else root.dataset.ready=root.querySelector('[data-ready="error"]')?'error':'true'
  }
  requestAnimationFrame(frame)
}
function wall(){
  const ids=everyday.filter(i=>!filter||Number(genes[i].drift>=.5)===filter-1)
  $('count').textContent=ids.length+' / '+seeds.length
  gallery($('wall'),ids,size+(size<48?23:12),dailyCard)
}
function cabinet(){
  const ids=rare.filter(i=>!rarity||genes[i].label===seq[rarity-1])
  gallery($('rareWall'),ids,Math.max(172,Math.ceil(rareSize*2.52)+46),rareCard)
}
function group(id,texts,on,change){
  const host=$(id)
  texts.forEach((s,i)=>{
    const b=el('button',s);b.setAttribute('aria-pressed',i===on)
    b.onclick=()=>{
      for(const c of host.children)c.setAttribute('aria-pressed',b===c)
      change(i)
    }
    host.append(b)
  })
}
function select(i,jump=false){
  index=i;variant=dressed(i);gaze=[0,0]
  const g=genes[i]
  base=baseFor(tex,g,448)
  $('number').textContent=label(i)+(i<seeds.length?' / 100':'')
  $('identity').textContent='SEED　'+g.seed.slice(0,14)+'…'+g.seed.slice(-8)
  $('identity').title=g.seed
  $('publicKey').value=key(i);$('derived').textContent=''
  $('kind').textContent=(g.heart?'精品爱心':g.label)+(g.drift>=.5?' · 偏轴':'')+'　/　无光影'
  $('rareJump').textContent=i<seeds.length?'稀有展柜　'+hits.length+' 颗 · '+hearts+' 颗爱心 ↓':'返回展柜 ↓'
  for(const [ix,name] of ['pure','face','anime'].entries())render($(name),g,ix===1?source(index):base,ix,variant)
  device();diagrams(g);selected()
  const c=base.getContext('2d').getImageData(134,128,1,1).data
  document.documentElement.style.setProperty('--iris','rgb('+Array.from(c).slice(0,3).join(',')+')')
  try{history.replaceState(null,'','#'+label(i))}catch{}
  if(jump)window.scrollTo(0,0)
}
function step(di){
  const subset=rare.filter(i=>!rarity||genes[i].label===seq[rarity-1])
  const group=index<seeds.length?everyday:subset.includes(index)?subset:rare
  select(group[(group.indexOf(index)+di+group.length)%group.length])
}
const hearts=hits.filter(h=>h.heart).length
function stat(title,num,foot){
  const p=el('p',title)
  p.append(el('b',num),el('small',foot));$('stats').append(p)
}
stat('另行抽取',scan.n.toLocaleString('en-US'),'真实随机 Ed25519 测试公钥')
function rate(title,n,aim){
  stat(title,(1000*n/scan.n).toFixed(2)+'‰',n+' / '+scan.n.toLocaleString('en-US')+'　目标约 '+aim+'‰')
}
rate('特殊瞳形 · 含爱心',hits.length,1)
rate('其中精品爱心 · 占全部',hearts,.1)
$('receipt').textContent='公钥原始字节按扫描顺序拼接 · SHA-256 '+scan.hash
$('verify').onclick=async()=>{
  const pk=$('publicKey').value.trim().toLowerCase()
  if(!/^[a-f0-9]{64}$/.test(pk)){$('derived').textContent='请输入 64 位十六进制测试公钥。';return}
  const domain=new TextEncoder().encode('ghost/iris/look/1\0')
  const buf=Uint8Array.from([...domain,...pk.match(/../g).map(v=>parseInt(v,16))])
  const s=hex(new Uint8Array(await crypto.subtle.digest('SHA-256',buf)))
  if(pk!==$('publicKey').value.trim().toLowerCase())return
  const pos=genes.findIndex(g=>g.seed===s)
  if(pos>=0&&index!==pos)select(pos)
  $('derived').textContent=(pos<0?'未收录':label(pos)+' · 已核对')+' / '+gene(s).label+' / '+s
}

function guides(g,show=true){
  const c=$('large').getContext('2d')
  c.drawImage(show?$('map'):atlas,0,0)
  if(!show){detail(g,false);return}
  c.save();c.scale(1024,1024)
  c.strokeStyle='white';c.lineWidth=.002;c.shadowColor='#13112e';c.shadowBlur=4
  for(let dx=-1;dx<=1;dx++)for(let dy=-1;dy<=1;dy++){
    c.save();c.translate(dx,dy)
    c.beginPath()
    for(let i=0;i<=720;i++)c.lineTo(...uv(g,ray(g,tau*i/720),0))
    for(let i=0;i<12;i++){
      const l=ray(g,tau*i/12)
      c.moveTo(...uv(g,l,0))
      for(let j=1;j<=25;j++)c.lineTo(...uv(g,l,j/25))
    }
    c.stroke();c.restore()
  }
  c.restore()
  detail(g,true)
}
// Re-project the sampling rays in a local, unwrapped window. Reading the
// torus directly here also works for traces that cross an atlas seam.
function detail(g,show){
  const ctx=$('detail').getContext('2d'),sz=384
  const span=g.s*3,unit=sz/span
  ctx.save();ctx.scale(unit,unit);ctx.translate(span/2-g.u,span/2-g.v)
  ctx.imageSmoothingEnabled=true
  for(let i=-1;i<=1;i++)for(let j=-1;j<=1;j++)ctx.drawImage(atlas,i,j,1,1)
  if(show){
    ctx.save();ctx.translate(g.u,g.v);ctx.rotate(g.turn)
    ctx.lineWidth=1.5/unit;ctx.strokeStyle='#fff';ctx.strokeRect(-g.s,-g.s,2*g.s,2*g.s)
    ctx.restore()
    ctx.lineWidth=1.3/unit;ctx.strokeStyle='#fffd';ctx.shadowColor='#1c1635';ctx.shadowBlur=3
    for(const f of [0,1]){
      ctx.beginPath()
      for(let i=0;i<=720;i++)ctx.lineTo(...uv(g,ray(g,tau*i/720),f))
      ctx.stroke()
    }
    for(let i=0;i<12;i++){
      const line=ray(g,tau*i/12)
      ctx.beginPath()
      for(let k=0;k<=32;k++)ctx.lineTo(...uv(g,line,k/32))
      ctx.stroke()
    }
    ctx.beginPath();ctx.arc(...uv(g,ray(g,0),1),5/unit,0,tau)
    ctx.fillStyle='#241934';ctx.fill();ctx.stroke()
  }
  ctx.restore()
}
function trace(e){
  const b=$('strip').getBoundingClientRect(),x=(e.clientX-b.x)/b.width,f=(e.clientY-b.y)/b.height
  const g=genes[index],t=tau*x,line=ray(g,t),r=line.edge+f*(1-line.edge)
  const [u,v]=uv(g,line,f)
  function dot(name,x,y,size){
    const ctx=$(name).getContext('2d')
    ctx.clearRect(0,0,$(name).width,$(name).height);ctx.drawImage(saved[name],0,0)
    ctx.beginPath();ctx.arc(x,y,size,0,tau)
    ctx.strokeStyle='#22152f';ctx.lineWidth=size*.65;ctx.stroke()
    ctx.strokeStyle='white';ctx.lineWidth=size*.35;ctx.stroke()
  }
  dot('map',1024*(u-Math.floor(u)),1024*(v-Math.floor(v)),24)
  dot('strip',768*x,146*f,8)
  dot('rays',180+171*r*Math.cos(t),180+171*r*Math.sin(t),11)
  $('angle').textContent=(360*x).toFixed(1)+'°　'+Math.round(100*f)+'%'
}
function untrace(){
  for(const name in saved){
    const c=$(name).getContext('2d')
    c.clearRect(0,0,$(name).width,$(name).height);c.drawImage(saved[name],0,0)
  }
  $('angle').textContent='0°　→　360°'
}
$('strip').onpointermove=trace
$('strip').onpointerleave=untrace
function diagrams(g) {
  const ctx=$('map').getContext('2d')
  ctx.drawImage(atlas,0,0)
  ctx.save();ctx.scale(1024,1024)
  for(let x=-1;x<=1;x++)for(let y=-1;y<=1;y++){
    ctx.save();ctx.translate(g.u+x,g.v+y);ctx.rotate(g.turn)
    for(const [width,col] of [[.012,'#170b3777'],[.005,'white']]){
      ctx.strokeStyle=col;ctx.lineWidth=width
      ctx.strokeRect(-g.s,-g.s,2*g.s,2*g.s)
    }
    ctx.restore()
    const [a,b]=uv(g,ray(g,0),1)
    ctx.beginPath();ctx.arc(a+x,b+y,.013,0,tau);ctx.fillStyle='#291c41';ctx.fill()
    ctx.lineWidth=.005;ctx.strokeStyle='white';ctx.stroke()
  }
  ctx.restore()
  const strip=$('strip'), c=strip.getContext('2d'), pixels=c.createImageData(strip.width,strip.height)
  for(let x=0;x<strip.width;x++){
    const line=ray(g,tau*x/strip.width)
    for(let y=0;y<strip.height;y++){
      const k=4*(y*strip.width+x)
      ink(tex,g,line,y/(strip.height-1),pixels.data,k)
      pixels.data[k+3]=255
    }
  }
  c.putImageData(pixels,0,0)
  const p=$('rays').getContext('2d')
  p.clearRect(0,0,360,360);p.drawImage(base,9,9,342,342)
  p.save();p.translate(180,180);p.scale(171,171)
  for(let j=0;j<12;j++){
    const t=j*tau/12,L=ray(g,t)
    p.save();p.rotate(t)
    p.strokeStyle=j?'#fffd':'white';p.lineWidth=j?.009:.025
    p.shadowColor='#201731';p.shadowBlur=4
    p.beginPath();p.moveTo(L.edge,0);p.lineTo(.985,0);p.moveTo(.93,-.04);p.lineTo(.985,0);p.lineTo(.93,.04);p.stroke()
    p.restore()
  }
  p.restore()
  for(const name of ['rays','strip','map']){
    const s=$(name)
    saved[name]??=canvas(s.width,s.height)
    saved[name].getContext('2d').clearRect(0,0,s.width,s.height)
    saved[name].getContext('2d').drawImage(s,0,0)
  }
  $('coords').innerText='U '+g.u.toFixed(3)+'　V '+g.v.toFixed(3)+'\n'+(g.turn*360/tau).toFixed(1)+'°　宽 '+(g.s*200).toFixed(1)+'%'
}
function device(){
  const g=genes[index],scale=1.15-.003*Number($('light').value)
  const layer=Number($('light').value)===50?base:baseFor(tex,g,320,scale)
  render($('oled'),g,layer,3,variant,gaze)
}
function trial(){
  const g=withDrift(genes[index],Number($('offset').value)/100)
  $('value').textContent=$('offset').value+'%'
  render($('trial'),g,baseFor(tex,g,384),0)
}
function demo(){
  render($('original'),genes[index],base,0);trial();$('lab').showModal()
}
$('offset').oninput=trial;$('demo').onclick=demo
$('expand').onclick=()=>{untrace();guides(genes[index]);$('clean').textContent='隐藏标记';$('zoom').showModal()}
$('clean').onclick=()=>{
  const show=$('clean').textContent==='显示标记'
  guides(genes[index],show)
  $('clean').textContent=show?'隐藏标记':'显示标记'
}
for(const b of document.querySelectorAll('.close'))b.onclick=()=>b.closest('dialog').close()
function showMode(){
  $('pickHuman').setAttribute('aria-pressed',!beanMode);$('pickBean').setAttribute('aria-pressed',beanMode)
  variant=dressed(index)
  render($('face'),genes[index],source(index),1,variant)
  if(style===1)wall()
  cabinet()
}
$('pickHuman').onclick=()=>{beanMode=false;showMode()}
$('pickBean').onclick=()=>{beanMode=true;showMode()}
$('theme').onclick=()=>{
  const dark=document.documentElement.dataset.theme!=='dark'
  document.documentElement.dataset.theme=dark?'dark':'light'
  $('theme').textContent=dark?'浅色模式':'深色模式'
  render($('face'),genes[index],source(index),1,variant);wall();cabinet()
}
$('prev').onclick=()=>step(-1);$('next').onclick=()=>step(1)
const note=t=>$('mountNote').textContent=t
function attempt(f){
  try{f()}catch(e){note(e instanceof SyntaxError?'请输入合法 JSON。':e.message)}
}
function decode(s){
  if(typeof s!=='string'||!s.length||s.length>120000)throw Error('请输入 1 至 120000 字符的 JSON。')
  const a=JSON.parse(s)
  mountSvg(a)
  return a
}
function put(a){
  $('jsonInput').value=JSON.stringify(a,null,2)
  if($('jsonInput').value.length>120000)$('jsonInput').value=JSON.stringify(a)
}
function example(){
  const oval=(fill,x,y,rx,ry=rx)=>({kind:'ellipse',cx:x,cy:y,rx,ry,fill})
  const star=(fill,x,y)=>({kind:'bezier',fill,start:[x,y-13],segments:[
    {op:'quad',c1:[x+1,y-1],to:[x+11,y]},{op:'quad',c1:[x+2,y+1],to:[x,y+13]},
    {op:'quad',c1:[x-2,y+1],to:[x-11,y]},{op:'quad',c1:[x-1,y-1],to:[x,y-13]}]})
  put({id:'satellite',instance_seed:newSeed(),layers:[
    {z:91,transform:{x:80,y:-63,turn:-24},jitter:{x:8,y:7,scale:.17,turn:17},
     shapes:[oval('#ad76bb',0,0,17),oval('#f6abbd',1,-2,16),oval('#ffe49d',0,0,26,5),
       oval('#ec97bd',0,-4,13,5),oval('#fff5cb',7,-10,4),star('#fff5ca',24,12)]},
    {z:95,transform:{x:63,y:-95},jitter:{x:19,y:8,scale:.34},shapes:[star('#ffdd78',0,0)]}
  ]})
  note('可编辑任意坐标、层深与浮动幅度，再挂到角色上。')
}
function lens(){
  return {id:'IceLens',instance_seed:newSeed(),layers:[
    {z:56,eye_targets:[0,1],opacity:.32,shapes:[
      {kind:'ellipse',cx:0,cy:0,rx:160,ry:160,fill:'#5477ee'}]},
    {z:57,eye_targets:[0,1],opacity:.64,jitter:{y:6},shapes:[
      {kind:'bezier',fill:'#6ce4fa',start:[-125,36],segments:[
        {op:'quad',c1:[0,103],to:[125,36]},{op:'line',to:[125,110]},
        {op:'line',to:[-125,110]}]}]}
  ]}
}
$('lens').onclick=()=>attempt(()=>{
  if(variant.assets.some(a=>a.id==='IceLens'))return remove('IceLens')
  const a=lens()
  put(a);install(JSON.stringify(a))
})
for(const {seed,title} of collection){
  const b=el('button',title)
  b.onclick=()=>attempt(()=>roll(seed))
  b.dataset.seed=seed
  $('prints').append(b)
}
function listItems(){
  $('stock').hidden=beanMode
  $('titleLook').textContent=' · '+collection.length+' 套　'+(variant.title||'')
  for(const b of $('prints').children)b.setAttribute('aria-pressed',b.dataset.seed===variant.instance_seed)
  $('lens').textContent=variant.assets.some(a=>a.id==='IceLens')?'卸下冰蓝美瞳':'试戴冰蓝美瞳'
  $('mounted').replaceChildren()
  $('lookSeed').textContent=variant.instance_seed.slice(0,10)+'…'
  $('rollSeed').value=variant.instance_seed
  $('qty').textContent=' · '+variant.assets.length+' 件'
  const control=(line,title,fn)=>{
    const b=el('button',title)
    b.onclick=()=>attempt(fn);line.append(b)
  }
  for(const item of variant.assets){
    const id=item.id,line=el('div'),title=el('span',variant.names[id]||id)
    line.dataset.item=id
    title.append(el('small',item.instance_seed.slice(0,8)+' · Z '+item.layers.map(l=>l.z).join('/')))
    line.append(title)
    control(line,'编辑',()=>{
      put(item);$('custom').open=true;note(id+' · 修改后点挂载替换，改编号可复制成另一件。')
      $('jsonInput').focus()
    })
    control(line,'重抽',()=>{
      const seed=newSeed()
      const built=outfit(variant.instance_seed,beanMode,{[id]:seed})
      const a=variant.custom?.includes(id)?null:built.assets.find(x=>x.id===id)
      const next=a??{...item,instance_seed:seed}
      replace(next,!a)
      note(a?'仅重抽此件。':'本件已换种子，只有带 jitter 的层会发生变化。')
    })
    control(line,'卸下',()=>remove(id))
    $('mounted').append(line)
  }
}
function proof(){
  $('outfit').textContent=label(index)+' · '+genes[index].label
  $('proof').replaceChildren()
  for(const n of sizes){
    const slot=el('div'),c=canvas(n)
    render(c,genes[index],source(index),1,variant);slot.append(c,el('small',n+' px'))
    $('proof').append(slot)
  }
  listItems()
}
function update(next){
  if(next.assets.length>48||JSON.stringify(next.assets).length>380000)throw Error('挂载数据过多，请先卸下部分配件。')
  for(const a of next.assets)mountSvg(a)
  variant=next;edited.set(tag(index),next)
  render($('face'),genes[index],source(index),1,variant)
  if($('looks').open)proof()
  const target=document.querySelector('[data-idx="'+index+'"] .head')||
    (style===1&&document.querySelector('[data-idx="'+index+'"] .daily'))
  if(target)render(target,genes[index],source(index),1,variant)
}
function roll(seed=newSeed()){
  const target=outfit(seed,beanMode)
  const custom=variant.custom??[]
  const kept=variant.assets.filter(a=>custom.includes(a.id))
  target.assets=target.assets.filter(a=>!custom.includes(a.id)).concat(kept)
  update({...target,custom})
  note('已生成新造型，保留自制资产。')
  return seed
}
function replace(a,custom){
  const assets=new Map(variant.assets.map(x=>[x.id,x]))
  assets.set(a.id,a)
  const ids=new Set(variant.custom||[])
  if(custom)ids.add(a.id)
  update({...variant,custom:[...ids],assets:[...assets.values()]})
}
function install(text){
  const a=decode(text);replace(a,true);note(a.id+' 已挂载。')
  return a.id
}
function remove(id){
  if(typeof id!=='string')throw Error('需要资产编号')
  update({...variant,assets:variant.assets.filter(x=>x.id!==id),custom:variant.custom?.filter(x=>x!==id)})
  note(id+' 已卸下。')
}
$('fit').onclick=$('editLook').onclick=()=>{
  $('looks').showModal();proof();$('looks').scrollTop=0
}
$('replay').onclick=()=>attempt(()=>roll($('rollSeed').value.trim()))
$('shuffle').onclick=$('reroll').onclick=()=>attempt(()=>roll())
$('resetParts').onclick=()=>{update(newVariant(index));note('已还原初始造型。')}
$('clearAll').onclick=()=>{update({...variant,assets:[],custom:[]});note('已卸下全部资产。')}
$('layerGuide').textContent='自由命名，图层数值越大越靠前。ellipse 使用中心和半径，bezier 使用起点与线段、二次或三次控制点。只接受结构化 JSON。图层可设 opacity（0 至 1）。美瞳添加 eye_targets，如 [0,1] 表示双眼，单眼用 [0] 或 [1]。以眼心为原点，横纵各 ±100 贴合眼框。'
$('example').onclick=example
$('mount').onclick=()=>attempt(()=>install($('jsonInput').value))
$('newSeed').onclick=()=>attempt(()=>{
  const asset=decode($('jsonInput').value)
  asset.instance_seed=newSeed();put(asset);note('重新挂载后，带 jitter 的层会重新采样。')
})
window.irisStudio=Object.freeze({mount:install,remove,generate:roll,read:()=>structuredClone(variant.assets)})
example()
let raf
function schedule(){cancelAnimationFrame(raf);raf=requestAnimationFrame(device)}
$('light').oninput=schedule
$('oled').onpointermove=e=>{
  const r=e.currentTarget.getBoundingClientRect()
  gaze=[(e.clientX-r.x)*2/r.width-1,(e.clientY-r.y)*2/r.height-1];schedule()
}
$('oled').onpointerleave=()=>{gaze=[0,0];schedule()}
group('styles',['固有色','贴纸角色','动漫光影','圆屏模拟'],style,i=>{style=i;wall()})
group('sizes',sizes.map(n=>n+' px'),2,i=>{size=sizes[i];wall()})
group('rareSizes',sizes.map(n=>n+' px'),2,i=>{rareSize=sizes[i];cabinet()})
group('filter',['全部','常规','偏轴'],0,i=>{filter=i;wall()})
group('rareFilter',['全部 '+hits.length,...seq.map(k=>k+' '+(scan.counts[k]||0))],0,i=>{rarity=i;cabinet()})
for(const a of document.querySelectorAll('a[href^="#"]')){
  a.onclick=e=>{e.preventDefault();$(a.hash.slice(1)).scrollIntoView()}
}
window.addEventListener('hashchange',()=>{
  const i=lookup(location.hash.slice(1))
  if(i<0)return
  document.querySelector('dialog[open]')?.close()
  select(i,true)
})
select(index);showMode()
if(['library','gallery'].includes(initialSection))requestAnimationFrame(()=>$(initialSection).scrollIntoView())
