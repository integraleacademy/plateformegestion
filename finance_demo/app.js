import {companies,active,name,byId,sum,round,group,add,months,diff,money,pct,ratio,fr,normal,ruleLabels,scenarioNames,horizons,duration,defaultSettings} from './base.js'
import {demo} from './fixture.js'
import {scope,forecast,metrics,history,profitability,attribution,campaignStats,net,reminders} from './engine.js'
import {notices,answer,periodReport,simulate,scenarios} from './analysis.js'
import {e,icon,act,btn,square,tile,pill,muted,note,empty,cell,head,card,duo,grid,num,line,tabs,select,options,filter,table,bar,summary,delta,spark,bankRing,legend,clearCharts,chart,draw} from './ui.js'
import {download} from './export.js'
const $=q=>document.querySelector(q),app=$('#app'),overlay=$('#overlay')
const server=$('meta[name=mode]').content==='server'
const save=(k,v)=>{try{localStorage.setItem('ig.demo.'+k,JSON.stringify(v))}catch{}}
function read(k,d){try{return JSON.parse(localStorage.getItem('ig.demo.'+k))??d}catch{return d}}
document.documentElement.classList.toggle('dark',read('dark',false))
let db,v,user={role:'direction',allowed:active,label:'Direction'},csrf='',timer,focusBack
const state={page:'home',co:'all',days:'30',horizon:'91',trend:'30',scenario:'base',kind:'in',status:'',fund:'',center:'',course:'',train:'sessions',ad:'campaign',channel:'',expense:'controls',cat:'',period:'day',decision:'hire',sim:{},chat:[],settings:server?defaultSettings:read('settings',defaultSettings),reads:read('reads',[]),journal:read('audit',[])}
const s=state
const pages={home:['Vue d’ensemble','LayoutDashboard'],cash:['Trésorerie','Wallet'],bills:['Factures','ReceiptText'],expenses:['Dépenses','ArrowLeftRight'],training:['Formations','GraduationCap'],ads:['Acquisition','Megaphone'],sim:['Simulateur','SlidersHorizontal'],reports:['Rapports','FileChartColumn'],assistant:['Assistant financier','Sparkles'],alerts:['Notifications','Bell'],settings:['Paramètres','Settings'],sources:['Connexions','Plug']}
const periods={7:'7 derniers jours',30:'30 derniers jours',90:'90 derniers jours',365:'12 mois · 365 j'}
const reportLabels={day:'Quotidien',week:'Hebdomadaire',month:'Mensuel',year:'Annuel'}
const logo='<div class="brand"><svg viewBox="0 0 42 44" fill="none" aria-hidden="true"><path d="M3 30V19l8-5v19l-8 5zm11 2V12l8-5v20zm11-7V6l8-5v19z" fill="#f4c45a"/><path d="m14 36 19-11v7l-10 6z" fill="#fffdf8"/></svg><div><strong>Intégrale</strong><em>FINANCE</em></div></div>'
function toast(txt){$('#toast').textContent=txt;clearTimeout(timer);timer=setTimeout(()=>$('#toast').textContent='',3200)}
async function api(url,body){
 const r=await fetch('/api/'+url,{method:body?'POST':'GET',headers:{'Content-Type':'application/json','X-CSRF':csrf},body:body?JSON.stringify(body):undefined,cache:'no-store'})
 if(!r.ok){if(r.status===401)login();throw Error('Accès refusé ou session expirée.')}
 return r.json()
}
function login(){close();db=null;v=null;app.innerHTML='<form class="card login stack" id="login"><img src="./mark.svg" alt=""><h1>Intégrale Finance</h1>'+muted('Espace protégé · Données de démonstration')+'<label>Identifiant<input name="login" required autocomplete="username"></label><label>Mot de passe<input name="password" type="password" required autocomplete="current-password"></label><button class="btn primary">Se connecter</button></form>'}
async function load(){
 if(server){const r=await api('session');user=r.user;s.archives=r.archives||[];csrf=r.csrf;s.settings={...defaultSettings,...r.settings};s.journal=r.journal||[];db=await api('data')}
 else db=demo()
 if(user.role==='planning'){
   app.innerHTML='<main class="stack">'+head('Planning des formations',btn('Se déconnecter','logout','','LogOut'),'Démonstration · Accès limité aux effectifs')+card('Sessions autorisées',table(['Formation','Centre','Date','Inscrits'],db.sessions.map(x=>[e(x.course),e(x.centre),fr(x.date,true),x.count+' / '+x.cap])))+'</main>'
   return
 }
 if(user.allowed.length<3)s.co=user.allowed[0]
 render()
}
function audit(msg){
 s.journal.unshift({at:new Date().toISOString(),msg,co:s.co})
 s.journal.length=Math.min(100,s.journal.length)
 if(!server)save('audit',s.journal)
}
function close(){overlay.innerHTML='';document.body.style.overflow='';if(focusBack?.isConnected)focusBack.focus({preventScroll:true})}
function modal(title,body){
 if(!overlay.innerHTML)focusBack=document.activeElement
 overlay.innerHTML='<div class="backdrop"><section class="drawer" role="dialog" aria-modal="true" aria-label="'+e(title)+'">'+head(title,square('X','close','Fermer'))+grid('stack',body)+'</section></div>'
 document.body.style.overflow='hidden';(overlay.querySelector('input[type=search]')||overlay.querySelector('button')).focus()
}
function navigate(page){
 if(!pages[page])return
 close();s.page=page;document.body.classList.remove('menu');render();window.scrollTo(0,0)
}
function nav(k){
 const [txt,ic]=pages[k]
 return '<button class="navItem '+(s.page===k?'selected ':'')+(k==='assistant'?'assist':'')+'" '+act('go',k)+(s.page===k?' aria-current="page"':'')+'>'+icon(ic)+txt+'</button>'
}
function scopeData(){return scope(db,s.co,+s.days,s.settings,user.allowed)}
function render(){
 if(!db)return
 clearCharts();v=scopeData()
 const isOff=byId(s.co)?.off,hasData=v.accounts.length>0,notifications=notices(v)
 const titles={home:'Situation au '+fr(v.today,true)+' · Vue de direction',cash:'Flux prévus et besoins de financement.',bills:'Créances, dettes, règlements et financements en cours.',expenses:'Débits, hausses et écarts de budget.',training:'Rentabilité par session, formation et centre.',ads:'De la dépense publicitaire à la marge par inscription.',sim:'Impact d’une décision sur les douze prochains mois.',reports:'Rapports de direction arrêtés à la fin de la veille.',assistant:'Des réponses calculées sur le périmètre sélectionné.',sources:'Sources disponibles et état des connexions.',settings:'Hypothèses, périmètre et traçabilité.',alerts:'Points de contrôle à examiner par la direction.'}
 const actions=['home','training','ads','expenses','assistant'].includes(s.page)?'<div class="field">'+icon('CalendarDays')+select('days',periods,s.days,'Période')+'</div>':''
 const content=isOff?card(byId(s.co).name,note(byId(s.co).note+' Aucun montant intégré.','warm')+grid('mTop',btn('Retour au groupe','company','all','Building2'))):!hasData&&!['settings','sources'].includes(s.page)?card('Données indisponibles',empty('Aucun compte disponible sur ce périmètre.')):({home,cash,bills,expenses,training,ads,sim,reports,assistant,settings,sources,alerts})[s.page]()
 app.innerHTML='<aside>'+logo+'<nav><div class="navCap">Pilotage</div>'+['home','cash','bills','expenses'].map(nav).join('')+'<div class="navCap">Analyse</div>'+['training','ads','sim','reports','assistant'].map(nav).join('')+'</nav><div class="navFoot">'+nav('sources')+nav('settings')+'<a class="navItem platformHome" href="./">'+icon('ArrowLeft')+'Retour à Finance</a><a class="navItem platformHome" href="../">'+icon('Building2')+'Plateforme Gestion</a><button class="profile" '+act('profile')+'><span class="avatar">IF</span><span class="grow ellipsis"><b>'+e(server?user.label:'Administration')+'</b>'+muted(user.role==='direction'?'Direction générale':'Consultation')+'</span>'+icon('ChevronsUpDown','sm')+'</button></div></aside><div class="mask" '+act('menu')+'></div><div class="shell"><header><div class="row">'+square('Menu','menu','Navigation','','mobile')+'<button class="row company" '+act('choose')+'>'+tile('Building2')+'<span class="ellipsis">'+name(s.co)+'</span>'+icon('ChevronDown','sm')+'</button></div><div class="row"><button class="flag" '+act('go','sources')+'><i></i><span class="desktopTag">Données fictives</span><span class="phoneTag">Démo</span></button><span class="vertical"></span>'+square('Search','search','Rechercher','','hidePhone')+square(document.documentElement.classList.contains('dark')?'Sun':'Moon','theme','Changer de thème')+square('Bell','go','Notifications','alerts',!isOff&&notifications.length&&!s.reads.includes(s.co+v.today)?'unread':'')+'</div></header><main><div class="between titleBlock"><div><h1>'+pages[s.page][0]+'</h1><p>'+e(titles[s.page])+'</p></div><div class="actions">'+(isOff?'':actions+(s.page==='home'?btn('Exporter','export','','Download','btn primary'):s.page==='cash'?scenarioSelect():s.page==='bills'?btn('Voir les échéances','go','cash','CalendarClock'):s.page==='alerts'?btn('Marquer comme lu','read','','CheckCheck'):''))+'</div></div><div class="stack">'+content+'</div><div class="foot">Démonstration privée · Aucune donnée bancaire réelle · EUR · '+e(name(s.co))+'</div></main></div>'
 document.title=pages[s.page][0]+' · Intégrale Finance'
 draw()
 if(s.page==='sim')updateSim()
}
const scenarioSelect=()=>select('scenario',scenarioNames,s.scenario,'Hypothèse de trésorerie')
function alertsList(n=50){
 const list=notices(v).slice(0,n)
 return list.length?grid('list',...list.map(([title,desc,page,c,entity])=>'<button class="notice" '+act('notice',page+(entity?':'+entity:''))+'>'+tile(({bills:'FileClock',cash:'TrendingDown',expenses:'Copy',ads:'Megaphone'})[page],c)+'<span class="grow"><b>'+title+'</b>'+muted(desc)+'</span>'+icon('ChevronRight','sm')+'</button>')):empty('Aucune alerte calculée.')
}
function movements(rows){
 return grid('list',...rows.map(r=>line(r.label,fr(r.date)+' · '+r.cat,num(r.amount,true),'movement',r.id,r.amount<0?'ArrowUpRight':'ArrowDownLeft',r.amount<0?'':'teal')))
}
function home(){
 const m=v.current,p=v.previous,h=history(v),f=forecast(v,+s.trend,s.scenario)
 const records=h.slice(-Math.min(h.length,+s.trend*2+1)),cut=records.length-1
 const hist=Array.from({length:15},(_,j)=>metrics(v,add(v.today,-round((14-j)*m.days/14)),m.days))
 const kpis=[['balance','Trésorerie disponible','Wallet','',v.balance,h[0].amount,h.filter((_,i)=>!(i%Math.max(1,round(m.days/18)))).map(x=>x.amount),'#2675e7'],['revenue','CA facturé','FileText','purple',m.revenue,p.revenue,hist.map(a=>a.revenue),'#8767dd'],['collected','CA encaissé','ArrowDownLeft','teal',m.collected,p.collected,hist.map(a=>a.collected),'#0ea58c'],['result','Résultat estimé','ChartNoAxesCombined','amber',m.result,p.result,hist.map(a=>a.result),'#e0a122']]
 return grid('metrics',...kpis.map(([k,t,i,c,n,b,values,color])=>summary(t,money(n),delta(n,b)+spark(values,color,k),i,c,'detail',k)))+
 grid('split',card('Évolution de la trésorerie',legend('Historique','Prévision')+chart(records,f.points,cut)+
 '<div class="between subline">'+muted('Projection à '+s.trend+' j · '+scenarioNames[s.scenario].toLowerCase())+'<b class="'+(f.balance<v.reserve?'red':'')+'">'+money(f.balance)+'</b></div>',tabs('trend',{7:'7 j',30:'30 j',90:'90 j'},s.trend)),
 card('Soldes bancaires',bankRing(v),square('MoreHorizontal','choose','Choisir une société'),'','bankCard'))+
 grid('split',card('Points d’attention',alertsList(3),btn('Tout voir','go','alerts','','link')),card('Derniers mouvements',movements(v.bank.slice(0,3)),btn('Journal','journal','','','link')))+
 card('Indicateurs de gestion',grid('three',...[
 ['Créances clients',v.receivable,'receivable'],['Dettes fournisseurs',v.payable,'payable'],['CA prévu à 30 j · réaliste',forecast(v,30).sales,'expect'],
 ['Charges fixes',m.totalFixed,'fixed'],['Charges variables',m.totalVariable,'variable'],['Masse salariale chargée',m.staff,'staff'],['Marge brute',m.gross,'gross'],['Seuil de rentabilité',m.threshold,'threshold'],['Échéances fiscales et sociales à 30 j',-sum(forecast(v,30).events.filter(x=>['Fiscalité','Cotisations'].includes(x.cat))),'tax']
 ].map(([t,n,k])=>line(t,['expect','tax'].includes(k)?'Prévision':['receivable','payable'].includes(k)?'Solde ouvert':m.days+' jours',num(n),'detail',k))),btn('Méthodes','methods','','','link'))+
 note('Les variations comparent deux périodes de même durée. La trésorerie est comparée au solde d’ouverture. Les calculs de gestion utilisent des montants fictifs sans TVA.')
}
function scheduleTable(events){
 return table(['Date','Libellé','Nature','>Montant'],events.map(x=>[fr(x.date,true),cell(x.label,x.cat),pill(x.source,x.source==='Échéance'?'blue':'amber'),num(x.amount,true,2)]),events.map(x=>x.ref?act('invoice',x.ref):act('event',x.id)))
}
function cash(){
 const n=duration(v.today,s.horizon),f=forecast(v,n,s.scenario),past=history(v,Math.min(n,60))
 const phrases={prudent:'Ventes non signées à 75 %, versements clients décalés de 21 jours.',base:'Ventes prévues à 100 %, échéances clients aux dates prévues. Retards reportés à J+7.',haut:'Ventes non signées à 110 %, rentrées clients avancées de 5 jours, au plus tôt à J+1.'}
 return grid('between wrap',tabs('horizon',horizons,s.horizon),btn('Journal bancaire','journal','','Landmark'))+
 grid('four',summary('Solde projeté',num(f.balance),fr(f.end,true),'Wallet','','flows','all'),summary('Entrées',num(f.inflow),muted('Prévision'),'ArrowDownLeft','teal','flows','in'),summary('Sorties',money(f.outflow),muted('Prévision'),'ArrowUpRight','amber','flows','out'),summary('Point bas',num(f.low.amount),fr(f.low.date,true),'TrendingDown',f.risk?'red':'','flows','low'))+
 note((f.risk?'Réserve franchie le '+fr(f.risk.date,true)+'. ':'Réserve préservée sur cet horizon. ')+phrases[s.scenario],f.risk?'warm':'success',f.risk?'TriangleAlert':'CircleCheck')+
 card('Trajectoire de trésorerie',legend('Historique',scenarioNames[s.scenario])+chart(past,f.points,past.length-1,v.reserve),btn('Réserve · '+money(v.reserve),'go','settings','','link'))+
 grid('three',...Object.entries(scenarioNames).map(([k,t])=>{const r=forecast(v,n,k);return summary(t,num(r.balance),muted('Minimum '+money(r.low.amount)),'ChartSpline',r.risk?'amber':'teal','tab','scenario:'+k)}))+
 (v.entities?card('Risque par société',table(['Société','>Disponible','>Point bas','Date','>Réserve','Alerte'],v.entities.map(x=>{const z=forecast(x,n,s.scenario);return [e(name(x.co)),money(x.balance),num(z.low.amount),fr(z.low.date,true),money(x.reserve),pill(z.risk?fr(z.risk.date,true):'Aucune',z.risk?'red':'teal')]}),v.entities.map(x=>act('company',x.co))),'','Les disponibilités de chaque société sont examinées séparément. Aucun transfert automatique entre comptes.'):'')+
 card('Projection hebdomadaire',table(['Semaine','>Entrées','>Sorties','>Variation','>Solde final'],f.weekly.map(x=>[fr(x.from)+' – '+fr(x.date,true),money(x.inflow),money(x.outflow),num(x.inflow-x.outflow,true),num(x.amount)]),f.weekly.map((x,i)=>act('week',String(i)))),btn('13 semaines','tab','horizon:91','','link'),'Sélectionne une semaine pour consulter les opérations. La dernière période peut être incomplète.')+
 card('Encaissements par payeur',fundTable(f.events.filter(x=>x.amount>0)))+
 card('Échéancier détaillé',scheduleTable(f.events),'','Les dates de versement restent des hypothèses.')
}
function fundTable(arr){
 return table(['Organisme ou client','Financement','Prochaine date','>Prévision'],group(arr,x=>x.label).map(([k,x])=>[e(k),e([...new Set(x.map(y=>y.cat))].join(', ')),fr(x[0].date,true),money(sum(x),2)]))
}
function invoiceTable(arr){
 return table(['Référence','Tiers','Échéance','>Net','>Réglé','>Solde','Statut'],arr.map(x=>[cell(x.id,fr(x.date,true)),cell(x.party,(x.fund||x.cat)+(x.deposit?' · Dépôt '+fr(x.deposit):'')),fr(x.next,true),money(net(x),2),money(x.paid,2),'<b>'+money(x.open,2)+'</b>',pill(x.status,x.overdue?'red':x.paid&&x.open?'amber':!x.open?'teal':'blue')]),arr.map(x=>act('invoice',x.id)))
}
function bills(){
 const all=v.bills.filter(f=>f.kind===s.kind)
 const arr=all.filter(x=>(!s.fund||x.fund===s.fund||x.cat===s.fund)&&(!s.status||({due:x.overdue,open:x.open,paid:!x.open,part:x.paid&&x.open,credit:x.credit})[s.status]))
 arr.sort((a,b)=>b.days-a.days||Number(!!b.open)-Number(!!a.open)||b.date.localeCompare(a.date))
 const f=forecast(v,365,s.scenario)
 return grid('four',summary('Créances clients',money(v.receivable),muted(v.ar.length+' factures'),'FileText','','billFilter','in:open'),summary('Dont en retard','<span class="red">'+money(v.overdue)+'</span>',muted('Clients · hors échéances futures'),'Clock','red','billFilter','in:due'),summary('Dettes fournisseurs',money(v.payable),muted(v.ap.length+' pièces'),'ReceiptText','amber','billFilter','out:open'),summary('Règlements partiels',String(v.open.filter(a=>a.paid).length),muted('Tous les tiers'),'Coins','teal','billFilter',(v.ar.some(x=>x.paid)?'in':'out')+':part'))+
 card('',grid('toolbar',tabs('kind',{in:'Clients',out:'Fournisseurs'},s.kind),filter('Référence ou tiers'),select('status',{'':'Tous les statuts',open:'Non soldées',due:'Échues',part:'Partielles',credit:'Avec avoir',paid:'Soldées'},s.status,'Statut'),select('fund',options(all.map(x=>x.fund||x.cat),'Tous les types'),s.fund,'Financeur ou poste'))+head(arr.length+' pièces · '+money(sum(arr,'open'))+' ouverts',btn('Rapprochements','matches','','ArrowLeftRight','link'))+invoiceTable(arr))+
 card('Encaissements en attente',fundTable(f.events.filter(x=>x.ref&&x.amount>0)),scenarioSelect(),'Par organisme ou client, selon les échéances non soldées.')
}
function expenses(){
 const a=v.anomalies,save=sum(a,'saving'),budget=round(s.settings.budget*100*v.days/30)
 const exp=v.bank.filter(x=>x.amount<0&&x.date>=v.current.start)
 const cats=group(exp,x=>x.cat).sort((a,b)=>sum(a[1])-sum(b[1]))
 const rows=exp.filter(x=>!s.cat||x.cat===s.cat)
 return grid('four',summary('Débits bancaires',money(-sum(exp)),muted(v.days+' jours'),'ArrowUpRight','','tab','expense:bank'),summary('Écart au budget',num(v.current.charges-budget,true).replace('good','high').replace('red','good').replace('high','red'),muted('Charges vs '+money(budget)),'Target','amber','detail','charges'),summary('Gain possible / mois',money(save),muted('Retour aux anciens prix'),'PiggyBank','teal','savings'),summary('Gain annualisé',money(save*12),muted('Estimation sur 12 mois'),'Coins','teal','savings'))+
 grid('between wrap',tabs('expense',{controls:'Contrôles',bank:'Opérations',recurring:'Récurrences'},s.expense),btn('Budget et seuils','go','settings','SlidersHorizontal'))+
 (s.expense==='bank'?card('',grid('toolbar',filter('Rechercher une dépense'),select('cat',options(exp.map(x=>x.cat),'Toutes catégories'),s.cat,'Catégorie'))+bankTable(rows)):
 grid('split',card(s.expense==='controls'?'Vérifications proposées':'Abonnements et débits réguliers',grid('list',...a.filter(x=>s.expense==='controls'?x.kind!=='Récurrent':['Récurrent','Hausse'].includes(x.kind)).map(x=>line(x.title,x.body,pill(x.kind,x.kind==='Hausse'||x.kind==='Doublon'?'amber':'blue'),'anomaly',x.id)))||empty()),card('Répartition des débits',grid('list',...cats.map(([k,x])=>'<button '+act('cat',k)+'><div class="between"><span>'+e(k)+'</span><b>'+money(-sum(x))+'</b></div><div class="row mTop">'+bar(sum(x)/sum(cats[0][1]))+'</div></button>')))))+
 note('Les alertes sont des indices à vérifier. Les gains sont conditionnels. Les prélèvements similaires ne sont jamais déduits automatiquement.')
}
function bankTable(rows){
 return table(['Date','Opération','Pièce','>Montant'],rows.map(b=>[fr(b.date,true),cell(b.label,b.id+' · '+b.cat),pill(b.proof===false?'À vérifier':b.ref||'Hors facture',b.proof===false?'amber':''),num(b.amount,true,2)]),rows.map(b=>act('movement',b.id)))
}
function courseFilters(){
 return select('center',options(v.sessions.map(x=>x.centre),'Tous les centres'),s.center,'Centre')+select('course',options(v.sessions.map(x=>x.course),'Toutes les formations'),s.course,'Formation')
}
const filtered=x=>(!s.course||s.course===x.course)&&(!s.center||s.center===x.centre)&&x.date>=v.current.start
function training(){
 if(!v.sessions.length)return empty('Les sessions concernent Intégrale Academy. Sélectionne cette société ou le groupe.')
 const all=profitability(v),arr=all.filter(filtered)
 const margin=sum(arr,'margin'),revenue=sum(arr,'sales'),count=sum(arr,'count')
 const detail=s.train==='sessions'
 const groups=group(arr,x=>detail?x.id:s.train==='course'?x.course:x.centre)
 const rows=groups.map(([k,a])=>{
   const first=a[0],gross=sum(a,'sales'),n=sum(a,'count'),cap=sum(a,'cap'),profit=sum(a,'margin'),fill=ratio(n,cap)
   return [cell(detail?first.course+' · '+k:k,detail?first.centre+' · '+fr(first.date,true):a.length+' sessions'),'<div class="row">'+n+' / '+cap+bar(fill)+' '+pct(fill,0)+'</div>',money(gross),money(sum(a,'direct')),money(sum(a,'extra')),num(profit,true),pill(pct(ratio(profit,gross)),profit<0?'red':'teal'),detail?(first.min==null?'Impossible':first.min>cap?pill(first.min+' > capacité','red'):first.min+' pers.'):a.filter(x=>x.margin<0).length+' en perte']
 })
 return grid('toolbar',courseFilters(),'<div class="grow"></div>'+muted('Charges indirectes')+select('rule',ruleLabels,s.settings.rule,'Clé de répartition'))+
 grid('four',summary('Stagiaires',String(count),muted(arr.length+' sessions'),'Users','','trainDetail'),summary('Remplissage',pct(ratio(count,sum(arr,'cap'))),muted(sum(arr,'cap')+' places'),'Gauge','purple','trainDetail'),summary('CA net facturé',money(revenue),muted(money(sum(arr,'paid'))+' perçus'),'FileText','','trainDetail'),summary('Marge estimée',num(margin),pill(pct(ratio(margin,revenue)),margin<0?'red':'teal'),'TrendingUp','teal','trainDetail'))+
 (arr.length?'':note('Aucune session sur cette période. Élargis la période pour voir les autres promotions.')+btn('Voir les 365 derniers jours','tab','days:365','CalendarDays'))+
 card('',grid('toolbar',tabs('train',{sessions:'Sessions',course:'Formations',centre:'Centres'},s.train),filter('Filtrer les lignes'))+
 table([detail?'Session':'Regroupement','Remplissage','>CA net','>Direct','>Indirect estimé','>Marge','>Taux',detail?'Minimum':'Sessions'],rows,groups.map(([k])=>act(detail?'session':'trainingGroup',k))))+
 card('Comparaison des centres',grid('three',...['Paris','Var','Cantal'].map(c=>{
    const a=all.filter(x=>x.centre===c&&(!s.course||s.course===x.course)&&x.date>=v.current.start)
    return summary(c,a.length?num(sum(a,'margin')):'—',muted(a.length+' sessions · '+pct(ratio(sum(a,'margin'),sum(a,'sales')))),'MapPin',sum(a,'margin')>=0?'teal':'amber','center',c)
 })),btn('Méthode','methods','','','link'),'Marge estimée, tous centres pour la formation et la période choisies.')+
 note('L’enveloppe de frais communs est ventilée par société et par tranche de 30 jours avant filtrage. En vue groupe, les refacturations internes appariées sont retirées. Les frais des autres structures restent au niveau groupe.')
}
function ads(){
 if(!v.campaigns.length)return empty('Aucune campagne sur cette société.')
 const all=attribution(v).filter(filtered),arr=all.filter(x=>!s.channel||x.channel===s.channel)
 const a=campaignStats(arr.filter(x=>x.spent)),un=campaignStats(all.filter(x=>!x.spent))
 const groups=group(arr,x=>s.ad==='campaign'?x.id:s.ad==='course'?x.course:x.channel)
 return grid('toolbar',courseFilters(),select('channel',options(v.campaigns.map(x=>x.channel),'Tous les canaux'),s.channel,'Canal'))+
 grid('four',summary('Dépenses médias',money(a.spent),muted(a.leads+' prospects'),'Megaphone'),summary('Coût / prospect',money(a.cpl,2),muted('Canaux payants'),'Users','purple'),summary('Coût / inscription',money(a.cac,2),muted(a.enrolled+' inscriptions'),'Target','teal'),summary('ROAS estimé',a.roas==null?'—':a.roas.toFixed(2)+' ×',muted(money(a.sales)+' de CA attribué'),'TrendingUp','amber'))+
 note(un.enrolled+' inscriptions sans origine connue, soit '+money(un.sales)+' de ventes estimées sur le périmètre formation et centre. Elles sont exclues du rendement publicitaire.','warm')+
 card('',grid('toolbar',tabs('ad',{campaign:'Campagnes',channel:'Canaux',course:'Formations'},s.ad),filter('Filtrer les lignes'))+table(['Source','>Dépense','>Leads','>Inscrits','>Coût / inscrit','>CA estimé','>Marge','>ROI net','Contrôle'],groups.map(([k,rows])=>{
    const c=campaignStats(rows),check=c.spent&&(!c.enrolled||c.cac>s.settings.maxCAC*100)
    return [cell(s.ad==='campaign'?rows[0].channel+' · '+rows[0].course:k,s.ad==='campaign'?k+' · '+rows[0].centre:rows.length+' lignes'),money(c.spent),c.spent?c.leads:'—',c.enrolled,money(c.cac,2),money(c.sales),num(c.margin,true),pct(c.roi),pill(!c.spent?'Sans source':check?'À examiner':'Suivi',check?'amber':!c.spent?'':'teal')]
 }),groups.map(([k])=>act('campaign',k))))+
 note('CA et coûts hors médias répartis au prorata des inscrits attribués. La marge retire aussi les dépenses de campagne, une seule fois. ROI net = marge estimée / dépenses médias. Une origine inconnue ne vaut pas une attribution organique.')
}
function sim(){
 const [title,inputs,help]=scenarios[s.decision]
 return grid('toolbar',select('decision',Object.fromEntries(Object.entries(scenarios).map(([k,x])=>[k,x[0]])),s.decision,'Décision'),scenarioSelect(),btn('Réinitialiser','resetSim','','RotateCcw'))+
 grid('third',card('Hypothèses',grid('stack',...inputs.map(([k,l,d])=>'<label>'+e(l)+'<input data-sim="'+k+'" type="number" step="any" min="0" value="'+e(s.sim[k]??d)+'"></label>'),note(help))),'<div id="simOutput" class="stack"></div>')+note('Les effets sont calculés avant impôt, hors amortissement, à réserve constante. Chaque décision est testée séparément. Aucun engagement financier n’est créé.')
}
function updateSim(){
 const root=$('#simOutput');if(!root)return
 clearCharts()
 try{
  const a=simulate(v,s.decision,s.sim,s.scenario)
  root.innerHTML=(a.annotation?note(a.annotation,'','Lightbulb'):'')+grid('two',summary('Écart de trésorerie',num(a.delta,true),muted('À douze mois')),summary('Effet sur le résultat',num(a.profit,true),muted('Sur douze mois')),summary('Variation des charges',money(a.charges),muted('Cumul estimé')),summary('Solde final',num(a.points.at(-1).amount),muted('Référence '+money(a.base.balance))))+
   card('Impact de la décision',legend('Sans décision','Avec décision')+chart(a.base.points,a.points,null,null,['Référence','Simulation']))+
   note('Point bas de '+money(a.low.amount)+' le '+fr(a.low.date,true)+'. '+(a.risk?'Passage sous la réserve le '+fr(a.risk.date,true)+'.':'La réserve de '+money(v.reserve)+' est préservée dans ce scénario.'),a.risk?'warm':'success')
  draw()
 }catch(err){root.innerHTML=note(err.message,'warm')}
}
function reports(){
 const r=periodReport(v,s.period)
 return grid('between wrap',tabs('period',reportLabels,s.period),grid('actions',btn('PDF','download','pdf','FileDown'),btn('Excel','download','xlsx','FileSpreadsheet','btn primary')))+
 card('Rapport '+reportLabels[s.period].toLowerCase(),grid('three',...r.items.map(([t,n,src])=>line(t,src,num(n)))),'',name(s.co)+' · Du '+fr(r.start,true)+' au '+fr(r.end,true)+' inclus · Soldes au '+fr(v.today,true))+
 grid('half',card('Priorités du jour',grid('list',...r.actions.map((t,i)=>line('Décision '+(i+1),t,'','','','ListChecks')))),card('Alertes et contrôles',alertsList(4)))+
 card('Échéances des sept prochains jours',scheduleTable(r.events))+card('Impayés clients prioritaires',invoiceTable(r.late))+
 card('Mouvements de la période',bankTable(r.cash),'',r.large.length+' dépenses dépassent le seuil de '+money(v.config.large*100)+'.')+
 (server?card('Rapports archivés à 8 h',grid('list',...s.archives.filter(x=>x.scope===s.co).map(x=>line(reportLabels[x.period],fr(x.day,true),pill('PDF','blue'),'archive',x.day+':'+x.period)))):'')+
 note(server?'Le serveur prépare les rapports à 8 h, heure de Paris, lorsqu’il est en fonctionnement.':'Cette démo calcule les rapports à l’ouverture. Le planificateur de 8 h (heure de Paris) est fourni dans la version serveur, non déployée.')
}
function citations(r){
 return r.ids.map(key=>{
   const kind=v.bills.some(x=>x.id===key)?'invoice':v.sessions.some(x=>x.id===key)?'session':v.bank.some(x=>x.id===key)?'movement':''
   return kind?btn(key,kind,key,'','link'):muted(key)
 }).join(' ')
}
function assistant(){
 const prompts=['Pourquoi mes dépenses augmentent ?','Quelles formations sont déficitaires ?','Qui doit encore nous payer ?','Quels risques de trésorerie ?','Quelles économies sont possibles ?','Puis-je recruter une secrétaire ?']
 return '<div class="assistant"><div class="row">'+icon('Sparkles','lg')+'<h2>Assistant financier</h2></div><p>Questions en français sur les chiffres de la démonstration. Calcul local, sans transfert externe. Les scénarios utilisent les hypothèses par défaut.</p>'+pill(name(s.co)+' · '+s.days+' jours')+'</div>'+
 card('',grid('stack',grid('two',...prompts.map((t,i)=>btn(t,'ask',t,'','prompt'))),...s.chat.map(([q,r])=>'<div class="question">'+e(q)+'</div><div class="answer"><p>'+e(r.body)+'</p><p class="subline">'+e(r.source)+' · Données fictives</p><p class="subline">'+citations(r)+'</p>'+btn('Vérifier le détail','answer',r.target+':'+r.key,'','link')+'</div>'),
 '<form id="chat" class="chatbox"><input aria-label="Question" name="q" placeholder="Pose une question sur tes chiffres…" required maxlength="400"><button class="btn primary" aria-label="Envoyer">'+icon('Send')+'</button></form>',s.chat.length?btn('Effacer la conversation','clearChat','','Trash2','link'):'',muted('Assistant spécialisé par thème. Les questions libres complexes, dates personnalisées et actions financières ne sont pas prises en charge.')))
}
function alerts(){return card('À vérifier',alertsList())+card('Contrôles des opérations',grid('list',...v.anomalies.filter(a=>a.kind!=='Récurrent').map(a=>line(a.title,a.body,pill(a.kind,'amber'),'anomaly',a.id))))}
function sources(){
 const sources=[
 ['Qonto','Préparation en lecture seule. Comptes, opérations et factures à rapprocher après validation explicite.','Aucun accès','Landmark'],
 ['CRM · Assistance','Prospects, identifiants de campagne, origine et consentement. Export de lecture dédié à valider.','À connecter','Users'],
 ['Gestion stagiaires','Sessions, règlements, références de facture, CPF, France Travail, OPCO, Chorus Pro et avoirs.','À connecter','GraduationCap'],
 ['Planning et admissions','Centres, dates, places et inscriptions. Dédupliquer les candidatures avant de compter les ventes.','À connecter','CalendarDays'],
 ['Google Ads et Meta Ads','Dépenses par campagne, date et devise. Nécessite les droits de lecture et les correspondances CRM.','À connecter','Megaphone'],
 ['Comptabilité et paie','Logiciel à identifier. Grand livre, journaux de paie et échéanciers à rapprocher.','À préciser','Files']]
 return note('Environnement isolé. Toutes les opérations, campagnes, personnes morales clientes et prévisions chiffrées sont fictives. Aucun ordre bancaire, envoi ni changement comptable.','warm','ShieldCheck')+
 card('Sources de données',grid('list',line('Jeu de démonstration',db.sessions.length+' sessions · '+db.invoices.length+' pièces · '+db.bank.length+' mouvements',pill('Actif','teal'),'','','Database','teal'),...sources.map(([t,d,b,i])=>line(t,d,pill(b),'','',i))))+
 card('Périmètre juridique',grid('list',...companies.filter(c=>user.allowed.includes(c.id)||user.role==='direction').map(c=>line(c.name+' · '+c.form,'SIREN '+c.siren+' · '+c.note,pill(c.off?'Exclue':'Démo',c.off?'amber':'blue'),'company',c.id))))+
 note('La consolidation est une vue de gestion provisoire. Les liens de contrôle et les dates d’entrée doivent être vérifiés avant tout usage réel.')
}
function settings(){
 const inputs=[['reserve','Réserve groupe (€)'],['budget','Budget de charges par 30 jours (€)'],['large','Dépense importante dès (€)'],['maxCAC','Coût maximal par inscription (€)']]
 return card('Seuils et répartition','<form id="prefs" class="stack">'+grid('two',...inputs.map(([k,t])=>'<label>'+t+'<input required type="number" name="'+k+'" min="0" max="100000000" step="0.01" value="'+s.settings[k]+'"></label>'),...user.allowed.map(k=>'<label>Réserve '+name(k)+' (€)<input required type="number" name="lim-'+k+'" min="0" max="100000000" step="0.01" value="'+(s.settings.limits?.[k]??byId(k).limit/100)+'"></label>'),'<label>Clé des coûts indirects'+select('prefRule',ruleLabels,s.settings.rule,'Clé des coûts indirects')+'</label>')+'<div class="actions"><button class="btn primary">Enregistrer</button>'+btn('Méthodes de calcul','methods')+'</div></form>')+
 card('Confidentialité',note(server?'Session authentifiée. Les droits sont contrôlés par le serveur.':'L’accès à cette démonstration utilise la connexion administrateur de Plateforme Gestion. Les préférences et l’historique local restent dans ce navigateur. Ce journal local est modifiable. Ne pas saisir de données réelles.')+grid('mTop actions',btn('Sources et sociétés','go','sources','Plug'),btn('Flux éliminés','eliminated','','Layers')))+
 card('Journal '+(server?'du serveur':'de démonstration'),s.journal.length?table(['Horodatage','Événement','Périmètre'],s.journal.map(a=>[new Date(a.at).toLocaleString('fr-FR',{timeZone:'Europe/Paris'}),e(a.msg),e(name(a.co)||'—')])):empty('Les modifications des réglages et les exports apparaîtront ici.'))
}
function sessionDetail(id){
 const a=profitability(v).find(x=>x.id===id);if(!a)return
 modal(a.course+' · '+a.centre,muted(id+' · '+fr(a.date,true)+' · '+a.hours+' heures')+
 grid('two',summary('Marge estimée',num(a.margin),pill(pct(a.rate),a.margin>=0?'teal':'red')),summary('Minimum',a.min==null?'Impossible':a.min+' inscrits',muted(a.cap+' places')))+
 grid('list',duo('Remplissage',a.count+' / '+a.cap+' · '+pct(a.fill)),duo('CA net',money(a.sales,2)),duo('Encaissements',money(a.paid,2)),duo('Coût d’acquisition par inscrit',money(sum(a.costs.filter(x=>['Acquisition hors publicité','Publicité'].includes(x.cat)),net)/a.count,2)))+
 head('Facturation')+invoiceTable(a.invoices)+head('Coûts directs · '+money(a.direct,2))+grid('list',...a.costs.map(x=>line(x.cat,x.party+' · '+(x.fixed?'fixe':'variable'),money(net(x),2),'invoice',x.id)))+
 head('Frais répartis · '+money(a.extra,2),pill('Estimation','amber'))+grid('list',...a.pool.map(x=>line(x.cat,x.label,money(x.amount,2),'invoice',x.id)))+
 note('Clé retenue · '+ruleLabels[s.settings.rule]+'. Minimum = coûts fixes et indirects divisés par la contribution moyenne par inscrit, arrondi au supérieur. L’enveloppe répartie est maintenue constante.')+btn('Comparer les formations','go','training'))
}
function invoiceDetail(id){
 const x=v.bills.find(a=>a.id===id)
 if(!x)return
 modal('Pièce '+id,head(x.party,pill(x.status,x.overdue?'red':'blue'),x.cat+' · '+name(x.co))+
 grid('list',duo('Date',fr(x.date,true)),duo('Montant brut',money(x.amount,2)),duo('Avoir '+(x.creditId||''),money(x.credit,2)),duo('Montant net',money(net(x),2)),duo('Réglé',money(x.paid,2)),duo('Solde',money(x.open,2)),duo('Échu',money(x.overdue,2)),x.deposit?duo('Dépôt Chorus Pro',fr(x.deposit,true)):'')+
 head('Règlements rapprochés')+(x.payments.length?movements(x.payments):muted('Aucun règlement constaté.'))+
 head('Échéancier initial')+grid('list',...x.terms.map(t=>duo(fr(t.date,true),money(t.amount,2))))+
 (x.session?btn('Voir la session '+x.session,'session',x.session,'GraduationCap'):'')+
 (x.open&&x.kind==='in'?head('Projet de relance',pill('Aucun envoi','amber'))+'<textarea id="draft" rows="10" aria-label="Brouillon de relance">'+e(reminders(x,v.today))+'</textarea>'+btn('Copier le texte','copy','','Copy'):''))
}
function detail(k){
 const m=v.current,f=forecast(v,30,'base'),a={
 balance:['Trésorerie disponible',v.balance,'Soldes bancaires de clôture. Les mouvements internes appariés sont neutralisés en vue groupe.',bankRing(v)+btn('Journal bancaire','journal')],
 revenue:['Chiffre d’affaires facturé',m.revenue,'Ventes émises nettes d’avoirs sur la période.',()=>invoiceTable(m.sales)],
 collected:['CA encaissé',m.collected,'Crédits rapprochés de ventes, quelle que soit la date de facturation.',()=>bankTable(m.receipts)],
 result:['Résultat estimé',m.result,'Ventes nettes moins charges de gestion. Hors amortissements, variation de stocks et impôt sur le résultat.',()=>grid('list',duo('Ventes nettes',money(m.revenue,2)),duo('Charges',money(m.charges,2)))+invoiceTable(m.invoices)],
 gross:['Marge brute',m.gross,'Ventes nettes moins coûts de production directs des sessions, hors publicité et acquisition commerciale.',()=>invoiceTable([...m.sales,...m.direct])],
 threshold:['Seuil de rentabilité',m.threshold,'Charges fixes / taux de marge sur coûts variables. Non calculable si la contribution est négative ou nulle.',()=>grid('list',duo('Fixes',money(m.totalFixed)),duo('Taux de contribution',pct(ratio(m.contribution,m.revenue))))+invoiceTable(m.invoices)],
 staff:['Masse salariale chargée',m.staff,'Salaires et cotisations de la période.',()=>invoiceTable(m.payroll)],
 fixed:['Charges fixes',m.totalFixed,'Charges engagées indépendantes des effectifs.',()=>invoiceTable(m.fixed)],
 variable:['Charges variables',m.totalVariable,'Postes variant avec les effectifs.',()=>invoiceTable(m.variable)],
 charges:['Charges de la période',m.charges,'Montant net des pièces et charges de gestion.',()=>invoiceTable(m.expenses)],
 receivable:['Créances clients',v.receivable,'Solde ouvert après déduction des avoirs et règlements.',()=>invoiceTable(v.ar)],
 payable:['Dettes fournisseurs',v.payable,'Solde fournisseur ouvert.',()=>invoiceTable(v.ap)],
 expect:['CA prévu à 30 j · réalisteours',f.sales,'Ventes à venir et produits budgétés, hors recouvrement des factures existantes.',()=>scheduleTable(f.events.filter(x=>x.sales||x.amount>0&&x.source==='Budget'))],
 tax:['Échéances fiscales et sociales',-sum(f.events.filter(x=>['Fiscalité','Cotisations'].includes(x.cat))),'Calendrier fictif à 30 jours.',()=>scheduleTable(f.events.filter(x=>['Fiscalité','Cotisations'].includes(x.cat)))]
 }[k]
 if(a)modal(a[0],'<div class="value">'+money(a[1],2)+'</div>'+note(a[2])+(typeof a[3]==='string'?a[3]:a[3]())+muted('Données fictives · '+name(s.co)+' · Période de gestion '+v.days+' j'))
}
function methods(){
 modal('Méthodes de calcul',grid('stack',...[
 ['Périmètre','La vue de gestion additionne les sociétés autorisées. Les deux écritures d’un flux interne sont retirées uniquement avec référence commune, contreparties réciproques, même date et montant opposé.'],
 ['Solde et prévisions','Le solde historique est reconstitué à rebours. La projection part du solde disponible, ajoute les restes à payer datés et les flux futurs non déjà facturés. Les échéances clients en retard sont reportées à sept jours en scénario réaliste.'],
 ['Factures et résultats','Ventes nettes d’avoirs, hors TVA supposée nulle dans la démo. Les encaissements sont liés aux références de factures. Le résultat de gestion exclut les investissements et le capital d’emprunt. Aucune clôture comptable.'],
 ['Rentabilité','Les coûts fixes directs, coûts par stagiaire et dépenses médias sont imputés à chaque session. Les frais communs sont répartis sur des tranches glissantes disjointes de 30 jours. Les centimes résiduels sont affectés sans perte.'],
 ['Sources','Données fictives de gestion et de banque. Les estimations de marge ou de rendement ne valent ni justificatifs ni prévisions garanties. Les paramètres et scénarios peuvent être modifiés.']
 ].map(([t,d])=>card(t,'<p class="muted small">'+d+'</p>')),btn('Vérifier les éliminations','eliminated')))
}
async function setSettings(settings){
 if(server)await api('preferences',settings)
 else save('settings',settings)
 s.settings=settings;s.chat=[];audit('Réglages mis à jour');render();toast('Réglages enregistrés')
}
async function ask(q){
 if(!q.trim())return
 s.chat.push([q,server?await api('answer',{co:s.co,days:+s.days,q}):answer(v,q)]);s.chat=s.chat.slice(-10);render();$('#chat input').focus();$('#chat').scrollIntoView({block:'end'})
}
function resetFilters(){Object.assign(s,{center:'',course:'',status:'',fund:'',channel:'',cat:'',chat:[]})}
async function action(k,id){
 const m=v?.current
 if(k==='menu'){document.body.classList.toggle('menu');return}
 if(k==='close')return close()
 if(k==='archive'){
   const [targetDate,period]=id.split(':')
   const r=await api('archive',{co:s.co,period,day:targetDate})
   download(r,'pdf');toast('Rapport archivé préparé');return
 }
 if(k==='go'||k==='notice'){
   if(byId(s.co)?.off)s.co=user.allowed.length===1?user.allowed[0]:'all'
   if(id==='alerts'){s.reads.push(s.co+v.today);save('reads',s.reads)}
   if(k==='notice'){const [page,co]=id.split(':');id=page;if(co)s.co=co;resetFilters();s.kind='in';s.status='due';s.expense='controls';if(id==='cash'){s.scenario='prudent';s.horizon='12m'}}
   return navigate(id)
 }
 if(k==='read'){s.reads.push(s.co+v.today);save('reads',s.reads);render();toast('Notifications lues');return}
 if(k==='theme'){const dark=document.documentElement.classList.toggle('dark');save('dark',dark);render();return}
 if(k==='profile')return modal('Espace de direction',note(server?'Session authentifiée de '+user.label:'Accès via le compte administrateur de Plateforme Gestion.')+btn('Paramètres','go','settings','Settings')+btn('Rechercher','search','','Search')+(server?btn('Se déconnecter','logout','','LogOut'):''))
 if(k==='logout'){await api('logout',{});location.reload();return}
 if(k==='choose')return modal('Choisir une société',grid('list',...(user.allowed.length>1?[line('Groupe consolidé',user.allowed.length+' sociétés · Flux internes neutralisés',s.co==='all'?icon('Check'):'','company','all','Layers')]:[]),...companies.filter(c=>user.allowed.includes(c.id)||user.role==='direction'&&c.off).map(c=>line(c.short,c.form+' · '+c.siren,c.off?pill('Hors cumul','amber'):s.co===c.id?icon('Check'):'','company',c.id,'Building2')))+btn('Consulter le périmètre','go','sources','ShieldCheck'))
 if(k==='company'){const oldOff=byId(s.co)?.off;s.co=id;resetFilters();s.sim={};navigate(oldOff||byId(id)?.off||s.page==='sources'?'home':s.page);return}
 if(k==='tab'){const [field,z]=id.split(':');s[field]=z;if(field==='days')s.chat=[];if(field==='kind'){s.fund='';s.status=''}render();return}
 if(k==='methods')return methods()
 if(k==='account'){
   const a=scope(db,id,+s.days,s.settings,user.allowed)
   return modal(name(id),summary('Solde bancaire',money(a.balance,2),muted(fr(a.today,true)))+btn('Consulter la société','company',id,'Building2')+head('Dernières opérations · société seule')+table(['Date','Libellé','>Montant'],a.bank.slice(0,20).map(x=>[fr(x.date),cell(x.label,x.internal?'Intragroupe':x.cat),num(x.amount,true,2)])))
 }
 if(k==='eliminated')return modal('Éliminations intragroupe',note('Chaque paire comprend une vente et une charge. Une seule face est utilisée pour le total ci-dessous.')+duo('Montant neutralisé sur '+v.days+' jours',money(sum(v.excluded.filter(x=>x.date>=m.start&&x.kind==='in'),net),2))+table(['Paire','Société','>Flux'],v.eliminatedCash.filter(x=>x.date>=m.start).map(x=>[cell(x.link,fr(x.date)),e(name(x.co)),num(x.amount,true,2)])))
 if(k==='detail')return detail(id)
 if(k==='journal')return modal('Journal bancaire',filter('Référence, tiers ou catégorie')+bankTable(v.bank.filter(x=>x.date>=m.start))+muted('Période sélectionnée · '+v.days+' jours'))
 if(k==='movement'){
   const b=v.bank.find(x=>x.id===id)
   if(b)return modal('Opération '+id,head(b.label,pill(b.cat,'blue'),fr(b.date,true))+'<div class="value">'+num(b.amount,true,2)+'</div>'+grid('list',duo('Société',name(b.co)),duo('Justificatif',b.proof?'Présent dans le scénario':'À vérifier'),duo('Référence',b.ref||'Hors facture'))+(b.ref?btn('Consulter la pièce','invoice',b.ref,'FileText'):'')+muted('Journal bancaire fictif'))
 }
 if(k==='flows'||k==='week'||k==='event'){
   const f=forecast(v,duration(v.today,s.horizon),s.scenario),w=f.weekly[+id]
   const events=f.events.filter(x=>k==='event'?x.id===id:k==='week'?x.date>=w.from&&x.date<=w.date:id==='in'?x.amount>0:id==='out'?x.amount<0:id==='low'?x.date<=f.low.date:true)
   if(k==='event'){
     const x=events[0];if(!x)return
     return modal('Hypothèse '+x.id,head(x.label,pill(x.cat),fr(x.date,true))+duo('Flux projeté',money(x.amount,2))+duo('Source',x.source)+duo('Société',name(x.co))+note('Scénario '+scenarioNames[s.scenario].toLowerCase()+'. Aucun paiement initié.'))
   }
   return modal('Détail des flux projetés',duo('Flux net',money(sum(events),2))+scheduleTable(events))
 }
 if(k==='billFilter'){[s.kind,s.status]=id.split(':');s.fund='';render();return}
 if(k==='invoice')return invoiceDetail(id)
 if(k==='matches')return modal('Rapprochement bancaire',note('Référence, société, sens, date et solde vérifiés avant imputation. Les montants ambigus restent à examiner.')+duo('Opérations rapprochées',v.matched.size)+duo('À examiner',v.pending.length)+(v.pending.length?bankTable(v.pending):'')+head('Règlements récents')+bankTable(v.bank.filter(b=>v.matched.has(b.co+'/'+b.id)).slice(0,50)))
 if(k==='copy'){const box=$('#draft');try{await navigator.clipboard.writeText(box.value);toast('Brouillon copié')}catch{box.select();toast('Texte sélectionné pour copie')}return}
 if(k==='cat'){s.cat=id;s.expense='bank';render();return}
 if(k==='savings')return modal('Économies conditionnelles',grid('list',...v.anomalies.filter(x=>x.saving).map(x=>line(x.title,x.body,money(x.saving)+'/mois','anomaly',x.id)))+note('Les économies dépendent du renouvellement et des conditions du contrat.'))
 if(k==='anomaly'){const a=v.anomalies.find(x=>x.id===id);return modal(a.title,note(a.body)+(a.kind==='Budget'?invoiceTable(a.items):a.kind==='Intragroupe'?grid('list',...a.items.map(x=>duo(x.id,x.link))):bankTable(a.items)))}
 if(k==='session')return sessionDetail(id)
 if(k==='trainDetail'||k==='trainingGroup'){
  const arr=profitability(v).filter(x=>filtered(x)&&(k==='trainDetail'||x[s.train]===id))
  return modal(id||'Détail des sessions',grid('list',...arr.map(x=>line(x.course+' · '+x.id,x.centre+' · '+x.count+' inscrits · '+fr(x.date),num(x.margin,true),'session',x.id))))
 }
 if(k==='center'){s.center=id;s.train='sessions';render();window.scrollTo(0,0);return}
 if(k==='campaign'){
   const a=attribution(v).filter(x=>filtered(x)&&(!s.channel||x.channel===s.channel)&&x[s.ad==='campaign'?'id':s.ad]===id)
   const z=campaignStats(a)
   return modal('Acquisition · '+id,grid('list',duo('Coût par prospect',money(z.cpl,2)),duo('CA attribué ou réparti',money(z.sales,2)),duo('Dépenses médias',money(z.spent,2)),duo('Marge estimée',money(z.margin,2)),duo('ROI net',pct(z.roi)))+head('Sessions concernées')+grid('list',...a.map(x=>line(x.course+' · '+x.channel,x.id+' · '+x.enrolled+' inscrits',money(x.sales),'session',x.session))))
 }
 if(k==='resetSim'){s.sim={};render();return}
 if(k==='ask')return ask(id)
 if(k==='clearChat'){s.chat=[];render();return}
 if(k==='answer'){const [page,key]=id.split(':');if(page==='training')s.train='sessions';if(page==='expenses')s.expense='controls';if(page==='sim'){s.decision=key==='adsSim'?'ads':key;s.sim={}}if(page==='bills'){s.kind=key==='debts'?'out':'in';s.status='open';s.fund=''}if(page==='cash'&&key==='risk'){s.scenario='prudent';s.horizon='12m'}s.center='';s.course='';s.channel='';navigate(page);return}
 if(k==='search')return modal('Rechercher',filter('Facture, session, opération…')+'<section id="hits">'+grid('list',...Object.entries(pages).map(([k,[t,i]])=>line(t,'',icon('ChevronRight'),'go',k,i)))+'</section>')
 if(k==='export'){s.exportPeriod=s.period;return modal('Exporter le rapport',grid('stack',muted('Rapport de direction · périodes glissantes terminées la veille'),select('exportPeriod',reportLabels,s.period,'Périodicité'),btn('Exporter en PDF','download','pdf','FileDown','btn primary'),btn('Exporter en Excel','download','xlsx','FileSpreadsheet'),btn('Voir le rapport','viewReport','','FileText')))}
 if(k==='viewReport'){s.period=s.exportPeriod;navigate('reports');return}
 if(k==='download'){
   const selected=overlay.innerHTML?s.exportPeriod:s.period
   const r=server?await api('report',{co:s.co,period:selected}):periodReport(v,selected)
   download(r,id);audit('Export '+id.toUpperCase()+' · '+reportLabels[selected]);toast('Rapport préparé');return
 }
}
document.addEventListener('click',ev=>{
 const el=ev.target.closest('[data-do]')
 if(ev.target.classList.contains('backdrop'))close()
 if(el){ev.preventDefault();action(el.dataset.do,el.dataset.id).catch(err=>{console.error(err);toast(err.message)})}
})
document.addEventListener('keydown',ev=>{
 if(ev.key==='Escape'){if(overlay.innerHTML)close();else document.body.classList.remove('menu')}
 if(ev.key==='Enter'&&ev.target.matches('tr[data-do]'))ev.target.click()
 if((ev.metaKey||ev.ctrlKey)&&ev.key==='k'&&db){ev.preventDefault();action('search','')}
 if(ev.key==='Tab'&&overlay.innerHTML){
   const list=[...overlay.querySelectorAll('button,input,textarea,select,tr[tabindex]')].filter(x=>x.offsetWidth)
   if(ev.shiftKey&&document.activeElement===list[0]){ev.preventDefault();list.at(-1)?.focus()}else if(!ev.shiftKey&&document.activeElement===list.at(-1)){ev.preventDefault();list[0]?.focus()}
 }
})
document.addEventListener('change',ev=>{
 const k=ev.target.dataset.key,x=ev.target.value
 if(!k||k==='prefRule')return
 if(k==='rule'){setSettings({...s.settings,rule:x}).catch(err=>toast(err.message));return}
 if(k==='exportPeriod'){s.exportPeriod=x;return}
 if(k==='decision')s.sim={}
 if(k==='days')s.chat=[]
 s[k]=x;render()
})
document.addEventListener('input',ev=>{
 const el=ev.target
 if(el.dataset.sim){s.sim[el.dataset.sim]=el.value;updateSim()}
 if(!el.hasAttribute('data-search'))return
 const q=normal(el.value)
 const hits=$('#hits')
 if(hits&&hits.parentElement.contains(el)){
 const index=[...v.bills.map(x=>[x.party,x.id+' · '+x.cat,money(net(x)),'invoice',x.id]),...v.sessions.map(x=>[x.course,x.id+' · '+x.centre,fr(x.date),'session',x.id]),...v.bank.map(x=>[x.label,x.id+' · '+x.cat,money(x.amount),'movement',x.id])]
 const a=index.filter(x=>normal(x.slice(0,3).join(' ')).includes(q)).slice(0,30)
 hits.innerHTML=a.length?grid('list',...a.map(x=>line(...x))):empty()
 }else{
 const box=el.closest('.card,.drawer')
 box.querySelectorAll('tbody tr').forEach(r=>r.hidden=!normal(r.textContent).includes(q))
 }
})
document.addEventListener('submit',async ev=>{
 ev.preventDefault();const f=ev.target,d=Object.fromEntries(new FormData(f))
 try{
 if(f.id==='chat')await ask(d.q)
 if(f.id==='login'){await api('login',d);await load()}
 if(f.id==='prefs'){
  const config={...s.settings,rule:f.querySelector('select').value,limits:{...s.settings.limits}}
  for(const [k,x] of Object.entries(d)){if(k.startsWith('lim-'))config.limits[k.slice(4)]=Number(x);else config[k]=Number(x)}
  await setSettings(config)
 }
 }catch(err){toast(err.message)}
})
window.addEventListener('resize',draw)
load().catch(err=>{if(!$('#login'))app.innerHTML='<div class="splash">Chargement impossible. Actualise la page.</div>';console.error(err)})
