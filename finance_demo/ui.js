import {icons} from './icons.js'
import {fr,round,money,pct,name,byId,sum,normal} from './base.js'
export const e=x=>String(x??'').replace(/[<>&"']/g,t=>({'<':'&lt;','>':'&gt;','&':'&amp;','"':'&quot;',"'":'&#39;'})[t])
export const icon=(k,s='')=>'<svg class="i '+s+'" aria-hidden="true" viewBox="0 0 24 24">'+(icons[k]||icons.CircleHelp)+'</svg>'
export const act=(k,id='')=>'data-do="'+e(k)+'" data-id="'+e(id)+'"'
export const btn=(title,k,id='',ico='',cls='btn')=>'<button class="'+cls+'" '+act(k,id)+'>'+(ico?icon(ico):'')+e(title)+'</button>'
export const square=(ico,k,title,id='',cls='')=>'<button class="square '+cls+'" '+act(k,id)+' title="'+e(title)+'" aria-label="'+e(title)+'">'+icon(ico,'lg')+'</button>'
export const tile=(ico,c='')=>'<span class="tile '+c+'">'+icon(ico)+'</span>'
export const pill=(x,c='')=>'<span class="pill '+c+'">'+e(x)+'</span>'
export const muted=(x)=>'<small>'+e(x)+'</small>'
export const note=(x,c='',i='Info')=>'<div class="note '+c+'">'+icon(i)+'<span>'+e(x)+'</span></div>'
export const empty=(x='Aucun élément pour cette sélection.')=>'<div class="empty">'+e(x)+'</div>'
export const cell=(title,desc='')=>'<div class="cell"><b>'+e(title)+'</b>'+(desc?muted(desc):'')+'</div>'
export const head=(title,actions='',sub='')=>'<div class="head"><div><h2>'+e(title)+'</h2>'+(sub?'<p>'+e(sub)+'</p>':'')+'</div>'+actions+'</div>'
export const card=(title,body,actions='',sub='',cls='')=>'<section class="card '+cls+'">'+(title?head(title,actions,sub):'')+body+'</section>'
export const duo=(x,y)=>'<div class="between"><span>'+e(x)+'</span><b>'+e(y)+'</b></div>'
export const grid=(cls,...parts)=>'<div class="'+cls+'">'+parts.join('')+'</div>'
export const num=(n,signed=false,d=0)=>'<span class="'+(n<0?'red':signed?'good':'')+'">'+(signed&&n>0?'+':'')+money(n,d)+'</span>'
export const line=(label,info,val,k='',id='',ico='',c='')=>'<'+(k?'button '+act(k,id):'div')+' class="row itembtn">'+(ico?tile(ico,c):'')+'<span class="grow cell"><b>'+e(label)+'</b>'+muted(info)+'</span><span class="right">'+val+'</span></'+(k?'button':'div')+'>'
export const tabs=(key,choices,on)=>'<div class="tabs">'+Object.entries(choices).map(([v,n])=>'<button '+act('tab',key+':'+v)+' aria-pressed="'+(String(on)===v)+'" class="'+(String(on)===v?'on':'')+'">'+e(n)+'</button>').join('')+'</div>'
export const select=(key,choices,on,label)=>'<select data-key="'+key+'" aria-label="'+e(label)+'">'+Object.entries(choices).map(([v,n])=>'<option value="'+e(v)+'" '+(String(on)===v?'selected':'')+'>'+e(n)+'</option>').join('')+'</select>'
export const options=(xs,hint)=>Object.fromEntries([['',hint],...[...new Set(xs.filter(Boolean))].sort().map(v=>[v,v])])
export const filter=hint=>'<label class="toolSearch">'+icon('Search')+'<input type="search" data-search placeholder="'+e(hint)+'" aria-label="'+e(hint)+'"></label>'
export const table=(labels,rows,attrs=[],cls='')=>!rows.length?empty():'<div class="scroll"><table class="'+cls+'"><thead><tr>'+labels.map(x=>'<th class="'+(x.startsWith('>')?'num':'')+'">'+e(x.replace(/^>/,''))+'</th>').join('')+'</tr></thead><tbody>'+rows.map((r,j)=>'<tr '+(attrs[j]?'tabindex="0" role="button" '+attrs[j]:'')+'>'+r.map((v,i)=>'<td class="'+(labels[i]?.startsWith('>')?'num':'')+'">'+v+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>'
export const bar=(n,color='var(--blue)')=>'<span class="bar"><i style="width:'+Math.min(100,Math.max(0,n*100))+'%;background:'+color+'"></i></span>'
export function summary(label,value,sub='',ico='',color='',k='',id=''){
 return '<'+(k?'button '+act(k,id):'div')+' class="metric"><span class="metricTitle">'+(ico?tile(ico,color):'')+e(label)+'</span><strong class="value">'+value+'</strong><span class="trend muted">'+sub+'</span></'+(k?'button':'div')+'>'
}
export function delta(n,p){
 if(!p)return muted('Sans référence')
 const c=n-p
 return '<span class="pill '+(c>=0?'teal':'red')+'">'+icon(c>=0?'TrendingUp':'TrendingDown')+(c>0?'+':'')+pct(c/Math.abs(p))+'</span>'
}
const path=(a,x,y)=>a.map((v,i)=>(i?'L':'M')+x(i).toFixed(2)+' '+y(v).toFixed(2)).join(' ')
export function spark(a,color,key){
 const lo=Math.min(...a),hi=Math.max(...a),points=path(a,i=>i*92/(a.length-1),v=>27-(v-lo)*23/(hi-lo||1))
 return '<svg class="spark" viewBox="0 0 92 32" preserveAspectRatio="none" aria-hidden="true"><defs><linearGradient id="sp'+key+'" x2="0" y2="1"><stop stop-color="'+color+'" stop-opacity=".2"/><stop offset="1" stop-color="'+color+'" stop-opacity=".01"/></linearGradient></defs><path d="'+points+'L92 32H0Z" fill="url(#sp'+key+')"/><path d="'+points+'" stroke="'+color+'" fill="none" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/></svg>'
}
export function bankRing(v){
 let pos=0;const total=sum(v.accounts,a=>Math.max(0,a.amount))
 return '<div class="ringBox"><svg viewBox="0 0 120 120" class="ring"><circle cx="60" cy="60" r="52" stroke="var(--line)" stroke-width="12" fill="none"/>'+v.accounts.map(a=>{
   const n=total?Math.max(0,a.amount)*100/total:0
   const c='<circle '+act('account',a.co)+' cx="60" cy="60" r="52" pathLength="100" stroke="'+byId(a.co).color+'" stroke-width="12" fill="none" stroke-dasharray="'+Math.max(0,n-(v.accounts.length>1?.8:0))+' 100" stroke-dashoffset="'+(-pos)+'"><title>'+e(name(a.co)+' · '+money(a.amount,2))+'</title></circle>';pos+=n;return c
 }).join('')+'</svg><div class="ringText"><small>Total disponible</small><strong>'+money(v.balance)+'</strong></div></div><div class="accounts">'+v.accounts.map(a=>'<button class="account" '+act('account',a.co)+'><i class="dot" style="background:'+byId(a.co).color+'"></i><span class="grow">'+e(name(a.co))+'</span><b>'+money(a.amount,2)+'</b></button>').join('')+'</div>'
}
export const legend=(a='Solde observé',b='Prévision')=>'<div class="legend"><span class="leg"><i class="line"></i>'+e(a)+'</span>'+(b?'<span class="leg"><i class="line dash"></i>'+e(b)+'</span>':'')+'</div>'
let charts=[]
export function clearCharts(){charts=[]}
export function chart(a,b=[],cut=null,threshold=null,labels=['Solde','Prévision']){
 const id=charts.push({a,b,cut,threshold,labels})-1
 return '<div class="chart" data-chart="'+id+'" tabindex="0" role="img" aria-label="'+e(labels.join(' et ')+', flèches gauche et droite pour naviguer')+'"></div>'
}
export function draw(){
 document.querySelectorAll('[data-chart]').forEach((el)=>{
 const data=charts[+el.dataset.chart];if(!data)return
 const {a,b,cut,threshold,labels}=data,w=el.clientWidth,h=el.clientHeight
 if(!a.length||!w)return
 const left=w>400?58:45,right=12,top=17,bottom=h-32,span=w-right-left
 const values=[...a,...b].map(x=>x.amount);if(threshold!==null)values.push(threshold)
 let high=Math.max(...values),low=Math.min(...values)
 const raw=(high-low||Math.max(1000,Math.abs(high)*.1))/4.3,unit=10**Math.floor(Math.log10(raw))
 const step=([1,1.25,1.5,2,2.5,3,4,5,6,7.5,8,10].find(n=>n*unit>=raw)||10)*unit
 low=Math.floor((low-step*.12)/step)*step; high=Math.ceil((high+step*.12)/step)*step
 const n=cut==null?a.length:a.length+b.length-1,x=i=>left+span*i/(n-1||1),y=t=>top+(high-t)/(high-low)*(bottom-top)
 const fmt=v=>Math.abs(v)>=100000?(v/100000).toLocaleString('fr-FR',{maximumFractionDigits:1})+' k€':money(v)
 let grid=''
 for(let z=low;z<=high+step/9;z+=step)grid+='<line class="grid" x1="'+left+'" y1="'+y(z)+'" x2="'+(w-right)+'" y2="'+y(z)+'"/><text x="'+(left-9)+'" y="'+(y(z)+4)+'" text-anchor="end">'+fmt(round(z))+'</text>'
 const dt=i=>a[i]?.date||b[i-cut]?.date
 const max=w<440?4:w<650?6:8
 for(let j=0;j<max;j++){const i=round(j*(n-1)/(max-1));grid+='<text x="'+x(i)+'" y="'+(h-5)+'" text-anchor="'+(j===max-1?'end':j===0?'start':'middle')+'">'+fr(dt(i))+'</text>'}
 const uid='a'+el.dataset.chart
 function linePath(set,offset,color,dash,g){
   if(!set.length)return ''
   const d=path(set.map(r=>r.amount),i=>x(offset+i),y)
   return '<defs><linearGradient id="'+g+'" x2="0" y2="1"><stop stop-color="'+color+'" stop-opacity=".19"/><stop offset="1" stop-color="'+color+'" stop-opacity=".005"/></linearGradient></defs><path d="'+d+'L'+x(offset+set.length-1)+' '+bottom+'H'+x(offset)+'Z" fill="url(#'+g+')"/><path d="'+d+'" stroke-width="2.65" fill="none" stroke-linejoin="round" stroke-linecap="round" stroke="'+color+'" '+(dash?'stroke-dasharray="6 5"':'')+'/>'
 }
 if(threshold!==null)grid+='<line x1="'+left+'" x2="'+(w-right)+'" y1="'+y(threshold)+'" y2="'+y(threshold)+'" stroke="var(--bad)" stroke-dasharray="3 5"/>'
 grid+=linePath(a,0,'var(--blue)',false,uid)+linePath(b,cut||0,'#dfa328',true,uid+'b')
 if(cut!=null)grid+='<line x1="'+x(cut)+'" x2="'+x(cut)+'" y1="13" y2="'+bottom+'" stroke="var(--dim)" stroke-dasharray="3 4"/><circle cx="'+x(cut)+'" cy="'+y(a.at(-1).amount)+'" r="5" fill="var(--blue)" stroke="var(--surface)" stroke-width="2"/><text x="'+x(cut)+'" y="10" text-anchor="middle">Aujourd’hui</text>'
 el.innerHTML='<svg viewBox="0 0 '+w+' '+h+'">'+grid+'<g class="cursor" visibility="hidden"><line y1="'+top+'" y2="'+bottom+'" stroke="var(--sub)" stroke-dasharray="3 3"/><circle r="5" fill="var(--blue)" stroke="var(--surface)" stroke-width="2"/></g></svg><div class="tip" hidden></div>'
 const tip=el.querySelector('.tip'),cur=el.querySelector('.cursor')
 let index=cut??n-1
 function show(i){
   index=Math.min(n-1,Math.max(0,i))
   const t=a[index],u=b[index-(cut||0)]
   tip.hidden=false;tip.innerHTML=fr(dt(index),true)+(t?'<br>'+e(labels[0])+' <strong>'+money(t.amount,2)+'</strong>':'')+(u&&index!==cut?'<br>'+e(labels[1])+' <strong>'+money(u.amount,2)+'</strong>':'')
   cur.setAttribute('visibility','visible');cur.setAttribute('transform','translate('+x(index)+',0)');cur.lastChild.setAttribute('cy',y((t||u).amount))
   tip.style.left=Math.max(0,Math.min(w-tip.offsetWidth,x(index)+(index>n/2?-tip.offsetWidth-12:12)))+'px';tip.style.top='12px'
 }
 el.onpointermove=el.onpointerdown=ev=>show(round((ev.clientX-el.getBoundingClientRect().left-left)*(n-1)/span))
 el.onpointerleave=el.onblur=()=>{tip.hidden=true;cur.setAttribute('visibility','hidden')}
 el.onkeydown=ev=>{if(['ArrowLeft','ArrowRight'].includes(ev.key)){ev.preventDefault();show(index+(ev.key==='ArrowRight'?1:-1))}}
 })
}
