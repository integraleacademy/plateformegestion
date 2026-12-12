import {active,name,byId,sum,group,round,ratio,split,add,diff,byDate,plans,defaultSettings,money,fr,pct,normal,months} from './base.js'

export const net=f=>f.amount-f.credit
const sign=f=>f.kind==='in'?1:-1
export const during=(r,start,end)=>r.date>=start&&r.date<=end
export function classify(r){
 const s=normal(r.label)
 return [['Publicité',/google ads|meta ads|facebook ads/],['Cotisations',/urssaf|retraite/],['Salaires',/paie|salaire/],['Logiciels',/cloud|logiciel|saas/],['Loyer',/loyer|bail/],['Fiscalité',/dgfip|impots/],['Emprunt',/echeance pret/]].find(([,re])=>re.test(s))?.[0]||'À classer'
}
// Only remove both sides if identity, date, parties, currency convention and opposite values agree.
export function eliminate(rows,ids,kind){
 const keep=rows.filter(v=>ids.includes(v.co))
 const removed=new Set(),problems=[]
 for(const [key,pair] of group(keep.filter(v=>ids.includes(v.internal)),v=>v.link)){
  const [a,b]=pair
  const opposite=kind==='invoice'?b&&a.kind!==b.kind&&net(a)===net(b):b&&a.amount===-b.amount
  if(key&&pair.length===2&&a.co!==b.co&&a.internal===b.co&&b.internal===a.co&&a.date===b.date&&opposite)pair.forEach(v=>removed.add(v.id))
  else problems.push(...pair)
 }
 return {rows:keep.filter(v=>!removed.has(v.id)),removed:keep.filter(v=>removed.has(v.id)),problems}
}
export function reconcile(invoices,bank,today){
 const map=new Map(invoices.map(f=>[f.co+'/'+f.id,{...f,payments:[],paid:0,open:net(f)}]))
 const pending=[],matched=new Set()
 for(const b of [...bank].sort(byDate)){
   const f=map.get(b.co+'/'+b.ref)
   if(!f||b.date>today||b.date<f.date||b.amount*sign(f)<=0||Math.abs(b.amount)>f.open||matched.has(b.co+'/'+b.id)){
     if(!b.cashOnly)pending.push(b)
     continue
   }
   f.paid+=Math.abs(b.amount);f.open-=Math.abs(b.amount);f.payments.push(b);matched.add(b.co+'/'+b.id)
 }
 const bills=[...map.values()]
 for(const f of bills){
   let used=f.paid
   f.left=[...(f.terms||[{date:f.due,amount:net(f)}])].sort((a,b)=>a.date.localeCompare(b.date)).map(t=>{
     const deducted=Math.min(t.amount,used);used-=deducted;return {...t,amount:t.amount-deducted}
   }).filter(t=>t.amount>0)
   f.next=f.left[0]?.date||f.due
   f.overdue=sum(f.left.filter(t=>t.date<today));f.days=f.overdue?diff(today,f.next):0
   f.status=!f.open?'Soldée':f.overdue?'Échue':f.paid?'Partielle':'En attente'
 }
 return {bills,pending,matched}
}
export function metrics(view,end,days){
 const start=add(end,1-days),between=r=>during(r,start,end)
 const invoices=view.bills.filter(between),sales=invoices.filter(f=>f.kind==='in'),expenses=invoices.filter(f=>f.kind==='out')
 const cash=view.bank.filter(between)
 const receipts=cash.filter(b=>b.amount>0&&view.matched.has(b.co+'/'+b.id))
 const fixed=expenses.filter(e=>e.fixed),variable=expenses.filter(e=>!e.fixed)
 const direct=expenses.filter(e=>e.session&&!['Publicité','Acquisition hors publicité'].includes(e.cat))
 const payroll=expenses.filter(e=>['Salaires','Cotisations'].includes(e.cat))
 const revenue=sum(sales,net),charges=sum(expenses,net),contribution=revenue-sum(variable,net)
 const threshold=contribution>0?Math.ceil(sum(fixed,net)*revenue/contribution):null
 return {start,end,days,invoices,sales,expenses,receipts,cash,fixed,variable,direct,payroll,revenue,charges,contribution,threshold,
  totalFixed:sum(fixed,net),totalVariable:sum(variable,net),staff:sum(payroll,net),gross:revenue-sum(direct,net),result:revenue-charges,
  collected:sum(receipts),inflow:sum(cash.filter(x=>x.amount>0)),outflow:-sum(cash.filter(x=>x.amount<0)),change:sum(cash)}
}
export function scope(db,co='all',days=30,settings={},allowed=active){
 const ids=co==='all'?active.filter(id=>allowed.includes(id)):[co].filter(id=>allowed.includes(id))
 const today=db.today, atDate=r=>r.date<=today
 const config={...defaultSettings,...settings}
 const accounts=db.accounts.filter(v=>ids.includes(v.co))
 const inv=eliminate(db.invoices.filter(atDate),ids,'invoice'),bk=eliminate(db.bank.filter(atDate),ids,'bank'),future=eliminate(db.plan,ids,'plan')
 const {bills,pending,matched}=reconcile(inv.rows,bk.rows,today)
 const open=bills.filter(b=>b.open>0),ar=open.filter(b=>b.kind==='in'),ap=open.filter(b=>b.kind==='out')
 const v={co,ids,config,days,today,accounts,bills,pending,matched,bank:bk.rows.map(b=>({...b,cat:b.cat||classify(b)})).sort(byDate).reverse(),
  plan:future.rows,ar,ap,open,balance:sum(accounts),receivable:sum(ar,'open'),payable:sum(ap,'open'),overdue:sum(ar,'overdue'),
  excluded:inv.removed,eliminatedCash:bk.removed,problems:[...inv.problems,...bk.problems,...future.problems],
  reserve:round(100*(co==='all'?config.reserve:(config.limits?.[co]??byId(co)?.limit/100??0))||0),
  sessions:db.sessions.filter(s=>ids.includes(s.co)&&atDate(s)),campaigns:db.campaigns.filter(s=>ids.includes(s.co)&&atDate(s))}
 v.current=metrics(v,today,days);v.previous=metrics(v,add(today,-days),days)
 v.anomalies=detect(v)
 // Un excédent en holding ne finance jamais implicitement le compte d'une filiale.
 if(ids.length>1)v.entities=ids.map(id=>scope(db,id,days,settings,allowed))
 return v
}
export function history(v,n=v.days){
 let bal=v.balance
 const a=[]
 const map=new Map(group(v.bank,x=>x.date).map(([k,arr])=>[k,sum(arr)]))
 for(let i=0;i<=n;i++){const date=add(v.today,-i);a.push({date,amount:bal});bal-=map.get(date)||0}
 return a.reverse()
}
export function forecast(v,days=91,scenario='base'){
 const {delay,rate}=plans[scenario],today=v.today,end=add(today,days)
 const flows=[]
 for(const f of v.open)for(const [i,t] of f.left.entries()){
    const n=diff(t.date,today)
    const eta=f.kind==='out'?Math.max(1,n):Math.max(1,(n<0?7:n)+delay)
    flows.push({date:add(today,eta),amount:sign(f)*t.amount,co:f.co,id:f.id+'·'+(i+1),ref:f.id,label:f.party,cat:f.fund||f.cat,fund:f.fund,source:'Échéance',due:t.date})
 }
 for(const p of v.plan){
   if(p.date<=today||p.ref&&v.bills.some(f=>f.id===p.ref&&f.co===p.co))continue
   const adjustable=p.sales&&!p.contract
   const amount=adjustable?round(p.amount*rate/100):p.amount
   const date=p.sales?add(today,Math.max(1,diff(p.date,today)+delay)):p.date
   flows.push({...p,date,amount,source:p.contract?'Vente signée':p.sales?'Hypothèse commerciale':'Budget'})
 }
 const events=flows.filter(r=>r.date<=end).sort(byDate)
 const points=[{date:today,amount:v.balance,inflow:0,outflow:0}],weekly=[]
 let balance=v.balance,j=0
 for(let i=1;i<=days;i++){
   const date=add(today,i);let inflow=0,outflow=0
   while(j<events.length&&events[j].date===date){
     const x=events[j++];if(x.amount>0)inflow+=x.amount;else outflow-=x.amount
   }
   balance+=inflow-outflow;points.push({date,amount:balance,inflow,outflow})
   if(i%7===0||i===days){
     const from=i-((i-1)%7),set=points.slice(from)
     weekly.push({from:points[from].date,date,inflow:sum(set,'inflow'),outflow:sum(set,'outflow'),amount:balance})
   }
 }
 return {events,points,weekly,end,balance,inflow:sum(points,'inflow'),outflow:sum(points,'outflow'),
    low:points.reduce((a,b)=>a.amount<=b.amount?a:b),risk:points.find(x=>x.amount<v.reserve),
    sales:sum(events.filter(x=>x.sales||x.amount>0&&x.source==='Budget'))}
}
export function profitability(v,rule=v.config.rule){
 const data=v.sessions.map(s=>{
   const linked=v.bills.filter(f=>f.session===s.id&&f.co===s.co)
   const invoices=linked.filter(f=>f.kind==='in'),costs=linked.filter(f=>f.kind==='out')
   const sales=sum(invoices,net),variable=sum(costs.filter(f=>!f.fixed),net),direct=sum(costs,net)
   return {...s,invoices,costs,sales,variable,direct,extra:0,pool:[],paid:sum(invoices,'paid')}
 })
 // Closed, disjoint 30-day management periods. No second charge in P&L.
 const bucket=x=>x.co+'/'+Math.floor(diff(v.today,x.date)/30)
 for(const [k,sessions] of group(data,bucket)){
   const weights=sessions.map(s=>rule==='equal'?1:s[rule==='trainees'?'count':rule])
   for(const bill of v.bills.filter(f=>f.pool&&f.kind==='out'&&bucket(f)===k)){
     const amounts=split(net(bill),weights.some(w=>w)?weights:weights.map(()=>1))
     sessions.forEach((s,i)=>{s.extra+=amounts[i];s.pool.push({id:bill.id,label:bill.party,cat:bill.cat,amount:amounts[i]})})
   }
 }
 return data.map(s=>{
   const margin=s.sales-s.direct-s.extra, contribution=s.sales-s.variable
   return {...s,margin,rate:ratio(margin,s.sales),fill:ratio(s.count,s.cap),min:contribution>0?Math.ceil((s.direct-s.variable+s.extra)*s.count/contribution):null}
 })
}
export function attribution(v,sessions=profitability(v)){
 const items=[]
 for(const s of sessions){
    const ads=v.campaigns.filter(c=>c.session===s.id&&c.co===s.co)
    if(!ads.length)continue
    const weights=ads.map(c=>c.enrolled)
    const rev=split(s.sales,weights),cost=split(s.direct+s.extra-sum(ads,'spent'),weights)
    ads.forEach((a,i)=>items.push({...a,sales:rev[i],cost:cost[i],margin:rev[i]-cost[i]-a.spent}))
 }
 return items
}
export function campaignStats(arr){
 const spent=sum(arr,'spent'),enrolled=sum(arr,'enrolled'),leads=sum(arr,'leads'),sales=sum(arr,'sales'),margin=sum(arr,'margin')
 return {spent,leads,enrolled,sales,margin,cpl:ratio(spent,leads),cac:spent?ratio(spent,enrolled):null,roas:ratio(sales,spent),roi:ratio(margin,spent)}
}
export function detect(v){
 const findings=[]
 const emit=(kind,title,body,items,saving=0)=>findings.push({kind,title,body,items,saving,id:kind+'-'+items[0]?.id})
 const expenses=v.bank.filter(x=>x.amount<0&&!x.internal&&!x.cashOnly)
 for(const [,rows] of group(expenses,x=>x.co+'/'+normal(x.label))){
   const recent=rows.filter(r=>diff(v.today,r.date)<v.days)
   if(!recent.length)continue
   const duplicates=new Set()
   for(const x of recent){
     if(duplicates.has(x.id))continue
     const pair=rows.filter(o=>o.amount===x.amount&&Math.abs(diff(o.date,x.date))<=1)
     if(pair.length>1){pair.forEach(t=>duplicates.add(t.id));emit('Doublon',x.label,'Débits identiques à un jour d’intervalle au plus. Comparer les pièces avant toute conclusion.',pair)}
   }
   const unique=rows.filter((x,i)=>!i||rows[i-1].date!==x.date)
   const [now,prev,older]=unique
   if(older&&[diff(now.date,prev.date),diff(prev.date,older.date)].every(d=>d>=25&&d<=35)){
     const baseline=unique.slice(2,5).map(x=>-x.amount).sort((a,b)=>a-b)
     const usual=baseline[Math.floor(baseline.length/2)]
     if(!['Salaires','Cotisations','Fiscalité','Intérêts'].includes(now.cat)){
       const delta=-now.amount-usual
       if(delta>usual*.08&&-prev.amount>usual*1.08)emit('Hausse',now.label,money(usual)+' auparavant, puis '+money(-now.amount)+' par mois. Gain théorique si retour à l’ancien tarif.',unique.slice(0,5),delta)
       else if(delta>usual*.6)emit('Inhabituel',now.label,money(-now.amount)+' contre une médiane de '+money(usual)+'. Demander le détail de la prestation.',unique.slice(0,5))
       else if(unique.slice(0,3).every(x=>x.amount===now.amount))emit('Récurrent',now.label,'Montant stable sur trois cycles. Vérifier l’usage et les conditions de renouvellement.',unique.slice(0,3))
     }
   }
 }
 const missing=expenses.filter(b=>b.proof===false&&diff(v.today,b.date)<v.days)
 if(missing.length)emit('Pièces',missing.length+' justificatifs à vérifier','Pièce absente du jeu de données. À rapprocher des archives fournisseurs.',missing)
 const budget=round(v.config.budget*100*v.days/30)
 if(v.current.charges>budget)emit('Budget','Budget dépassé de '+money(v.current.charges-budget),'Plafond proratisé sur '+v.days+' jours, soit '+money(budget)+'.',v.current.expenses)
 if(v.pending.length)emit('Rapprochement','Opérations en attente','Référence absente ou incohérente. Aucun rapprochement forcé.',v.pending)
 if(v.problems.length)emit('Intragroupe','Paire incomplète','Flux conservés, contreparties à vérifier.',v.problems)
 return findings
}
export function reminders(f,today){
 const txt=f.fund==='Chorus Pro'?'Pouvez-vous confirmer le statut du dépôt Chorus Pro du '+fr(f.deposit,true)+' et nous indiquer la date de mise en paiement prévue ?':
   ['CPF','OPCO','France Travail'].includes(f.fund)?'Pourriez-vous confirmer la complétude du dossier et la date de versement prévue ?':
   f.days>20?'Merci de régulariser les échéances en retard ou de nous indiquer les difficultés rencontrées.':'Pouvez-vous nous confirmer la date de règlement prévue ?'
 return 'Objet – Suivi de la facture '+f.id+'\n\nBonjour,\n\nSauf erreur de notre part, au '+fr(today,true)+', le solde de la facture '+f.id+' est de '+money(f.open,2)+', dont '+money(f.overdue,2)+' échus. '+txt+'\n\nSi le règlement a déjà été effectué, merci de ne pas tenir compte de ce message.\n\nBien cordialement,\n'+name(f.co)
}
