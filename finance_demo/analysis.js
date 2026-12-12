import {add,months,diff,sum,group,money,round,ratio,normal,fr,name,pct,ruleLabels,byDate} from './base.js'
import {net,forecast,profitability,attribution,campaignStats,metrics} from './engine.js'
export const scenarios={
 hire:['Recruter un salarié',[['salary','Brut mensuel (€)',2100],['rate','Charges employeur (%)',38],['extras','Autres frais mensuels (€)',150],['start','Équipement initial (€)',1100]],'Taux saisi à titre illustratif. Vérifier la convention, les aides et cotisations avec le gestionnaire de paie.'],
 shock:['Baisse des ventes',[['loss','Baisse du CA (%)',20],['flex','Coûts évités par euro de CA perdu (%)',0]],'Les factures déjà émises restent exigibles. La baisse porte sur les ventes futures non signées.'],
 center:['Ouvrir un centre',[['start','Travaux et matériel (€)',45000],['extra','Charges fixes par mois (€)',6800],['sales','Ventes mensuelles (€)',13000],['var','Charges variables (%)',35],['lag','Délai avant les ventes (mois)',2]],'Démarrage à coûts fixes immédiats. Ventes encaissées le mois de réalisation, sans décalage de TVA.'],
 premises:['Acheter ou louer',[['price','Prix du bien (€)',700000],['down','Apport (€)',120000],['fees','Frais d’achat (€)',50000],['interest','Taux annuel (%)',3.9],['years','Durée (années)',20],['rent','Loyer mensuel remplacé (€)',5100],['running','Entretien mensuel (€)',520]],'Écart achat contre maintien du loyer saisi. Hors assurance, revente, fiscalité et amortissement. Le capital remboursé affecte seulement la trésorerie.'],
 ads:['Augmenter la publicité',[['ads','Budget mensuel en plus (€)',1200],['extra','Inscriptions en plus par mois',1],['price','Prix unitaire (€)',1700],['cost','Coût par inscrit (€)',530]],'Inscriptions additionnelles supposées, sans garantie de conversion ni de capacité.'],
 prices:['Revoir les tarifs',[['rate','Hausse tarifaire (%)',5],['loss','Baisse des volumes (%)',2]],'Ventes non signées seulement. Coûts supposés constants, variation des volumes paramétrable.'],
 objective:['Atteindre un objectif',[['goal','Marge supplémentaire visée (€)',15000],['price','Prix par stagiaire (€)',1700],['cost','Coût variable (€)',545],['extra','Coûts fixes supplémentaires (€)',2500]],'Effectif minimum arrondi au supérieur. Vérifier la capacité et les paliers de coût des sessions.'],
 invest:['Investir sur fonds propres',[['start','Montant investi (€)',30000],['gain','Gain mensuel net (€)',300]],'Décaissement immédiat sans emprunt. Gain supposé dès le premier mois, hors amortissement et fiscalité.']
}
export function simulate(v,type,values={},scenario='base'){
 const entry=scenarios[type];if(!entry)throw Error('Simulation inconnue')
 const a={}
 for(const [k,,def] of entry[1]){
    const x=Number(values[k]??def)
    if(!Number.isFinite(x)||x<0||x>100000000||(['rate','loss','flex','var','interest'].includes(k)&&x>100)||(['lag','years'].includes(k)&&(!Number.isInteger(x)||x>60))||(['extra'].includes(k)&&type==='ads'&&!Number.isInteger(x)))throw Error('Vérifier les montants, pourcentages et durées.')
    a[k]=x
 }
 const duration=diff(months(v.today,12),v.today)
 const base=forecast(v,duration,scenario),changes=[]
 let annotation='',charges=0,profit=0
 function post(date,flow,expense=0,pnl=flow){charges+=round(expense);profit+=round(pnl);changes.push({date,amount:round(flow)})}
 const begin=add(v.today,1),start=round((a.start||0)*100)
 if(start)post(begin,-start,0,0)
 let loan=0,pmt=0,i=0
 if(type==='premises'){
   if(a.down>a.price||!a.years)throw Error('Apport supérieur au prix ou durée nulle.')
   loan=round((a.price-a.down)*100);i=a.interest/1200;pmt=round(i?loan*i/(1-(1+i)**(-a.years*12)):loan/(a.years*12))
   post(begin,-100*(a.down+a.fees),0,0)
   annotation='Mensualité indicative de '+money(pmt,2)+' sur '+a.years+' ans.'
 }
 if(type==='objective'){
   if(a.price<=a.cost)throw Error('Objectif impossible avec une contribution unitaire nulle ou négative.')
   const n=Math.ceil((a.goal+a.extra)/(a.price-a.cost))
   annotation=n+' stagiaire'+(n>1?'s':'')+' en plus pour atteindre cette marge.'
   post(begin,-100*a.extra,100*a.extra)
   post(add(v.today,30),100*n*(a.price-a.cost),100*n*a.cost)
 }
 if(type==='shock'||type==='prices'){
   for(const e of base.events.filter(e=>e.sales&&!e.contract)){
     const diff=round(e.amount*((1-a.loss/100)*(1+(a.rate||0)/100)-1))
     const expense=round(diff*(a.flex||0)/100)
     post(e.date,diff-expense,expense)
   }
 }
 for(let m=0;m<12;m++){
   const d=months(begin,m)
   if(type==='hire'){const full=round((a.salary*(1+a.rate/100)+a.extras)*100);post(d,-full,full);annotation=money(full,2)+' de coût employeur mensuel.'}
   if(type==='center'){const rev=m>=a.lag?a.sales*100:0,cost=a.extra*100+round(rev*a.var/100);post(d,rev-cost,cost)}
   if(type==='ads'){const cost=100*(a.ads+a.extra*a.cost);post(d,100*a.price*a.extra-cost,cost)}
   if(type==='invest')post(months(v.today,m+1),100*a.gain)
   if(type==='premises'){
     const interest=round(loan*i),payment=Math.min(pmt,loan+interest),saved=100*(a.rent-a.running)
     loan-=payment-interest;post(d,saved-payment,interest-saved,saved-interest)
   }
 }
 const daily=new Map(group(changes,c=>c.date).map(([k,x])=>[k,sum(x)]))
 let delta=0
 const points=base.points.map(p=>{delta+=daily.get(p.date)||0;return {...p,amount:p.amount+delta}})
 const headroom=Math.max(0,base.low.amount-v.reserve)
 if(type==='invest')annotation='Plafond immédiat indicatif, sans gain futur, de '+money(headroom)+'.'
 return {base,points,charges,profit,delta,annotation,headroom,low:points.reduce((a,b)=>a.amount<b.amount?a:b),risk:points.find(r=>r.amount<v.reserve)}
}
export function notices(v){
 const a=[],f=forecast(v,365,'prudent')
 if(v.problems.length)a.push(['À réconcilier','Une paire interne est incomplète. Contrôler le total.','expenses','red'])
 if(v.overdue)a.push(['Échéances clients en retard',money(v.overdue)+' échus sur '+v.ar.filter(x=>x.overdue).length+' factures.','bills','red'])
 for(const x of v.entities||[]){
   const local=forecast(x,365,'prudent')
   if(local.low.amount<0)a.push([name(x.co)+' · risque de découvert','Minimum prudent de '+money(local.low.amount)+' le '+fr(local.low.date,true)+'.','cash','red',x.co])
 }
 if(f.risk)a.push(['Seuil de trésorerie','Scénario prudent sous la réserve le '+fr(f.risk.date,true)+'.','cash','amber'])
 const d=v.anomalies.find(x=>x.kind==='Doublon')
 if(d)a.push(['Double débit possible',d.title+' · '+money(-d.items[0].amount)+' à vérifier.','expenses','amber'])
 const ups=sum(v.anomalies,'saving')
 if(ups)a.push(['Tarifs à renégocier',money(ups*12)+' par an si les anciens prix sont rétablis.','expenses','blue'])
 const ad=attribution(v).find(x=>x.spent&&!x.enrolled&&x.date>=v.current.start)
 if(ad)a.push(['Campagne à examiner',ad.channel+' · '+ad.course+' • '+money(ad.spent)+' sans inscription attribuée.','ads','amber'])
 return a
}
export function periodReport(v,period='day'){
 const n=({day:1,week:7,month:diff(v.today,months(v.today,-1)),year:diff(v.today,months(v.today,-12))})[period]
 if(!n)throw Error('Période inconnue')
 const m=metrics(v,add(v.today,-1),n),f=forecast(v,30),alert=notices(v)
 const items=[
  ['Solde à la date du rapport',v.balance,'Banque'],['Encaissements',m.inflow,'Banque'],['Décaissements',m.outflow,'Banque'],
  ['Variation nette',m.change,'Banque'],['Ventes facturées',m.revenue,'Factures'],['Charges engagées',m.charges,'Pièces de gestion'],
  ['Résultat simplifié',m.result,'Estimation'],['Créances ouvertes',v.receivable,'Échéancier'],['Dont échues',v.overdue,'Échéancier'],['Dettes ouvertes',v.payable,'Échéancier'],
  ['Point bas à 30 jours',f.low.amount,'Prévision réaliste'],['Solde à 30 jours',f.balance,'Prévision réaliste']
 ]
 const actions=[]
 if(v.overdue)actions.push('Vérifier les dossiers en retard et valider les projets de relance avant envoi.')
 if(v.anomalies.some(a=>a.kind==='Doublon'))actions.push('Comparer les références et les pièces des débits similaires.')
 if(alert.some(a=>a[2]==='cash'))actions.push('Revoir la date des investissements et tester un décalage des encaissements.')
 if(!actions.length)actions.push('Valider les hypothèses, les charges et les échéances de la semaine.')
 return {today:v.today,period,scope:name(v.co),start:m.start,end:m.end,items,accounts:v.accounts,cash:m.cash,
   large:m.cash.filter(r=>-r.amount>=v.config.large*100),events:f.events.filter(r=>r.date<=add(v.today,7)),
   late:v.ar.filter(r=>r.overdue).sort((a,b)=>b.days-a.days),alert,actions,
   anomalies:v.anomalies.filter(a=>a.kind!=='Récurrent').map(a=>[a.kind,a.title,a.body])}
}
// Classement local des questions. Les réponses et leurs références proviennent des calculs.
const examples={
 cash:'trésorerie solde argent liquidités banque bancaire disponible diminution diminue baisse cash disponible comptes',
 expenses:'dépenses dépenses charges coûts augmentent hausse évoluent augmentation pourquoi dépenses fournisseurs',
 margins:'formation formations rentables rentable rentabilité session sessions centre marge bénéfice déficitaire déficitaires performance',
 due:'impayés payer doivent clients créances impayées factures retard versements financeurs relance dû reste encaisser',
 debts:'fournisseurs dettes régler payer fournisseurs échéances décaissement cotisations fiscalité loyers',
 risk:'risque risques alerte tension risque prévoir prévisionnel prévisions anticiper découvert attention',
 saving:'économies économies économiser réduire éviter abonnements dépenses inutiles hausse doublons',
 ads:'publicité acquisition annonces campagnes google meta ads publicité prospects inscriptions',
 decisions:'décisions améliorer rentabilité faire aujourd’hui priorités conseils recommandations actions direction',
 sales:'ventes chiffre affaires facturé encaissé résultat CA recettes',
 hire:'recruter embaucher secrétaire embauche salarié salaire employeur',
 shock:'baisse chute perdre ventes baisser baisse 20 % du chiffre affaires',
 invest:'investir investissement investissements capacité budget disponible financer'
}
const tokens=s=>normal(s).split(/[^a-z0-9]+/).filter(w=>w.length>2||w==='ca').filter(w=>!['les','des','mes','que','qui','quel','une','pour','sur','mon','est','pourquoi','comment','sont','plus','faire','quels','dans','quelles','quelle','peux','puis'].includes(w))
const vectors=Object.entries(examples).map(([k,x])=>[k,tokens(x)])
export function intent(q){
 const t=tokens(q),f=normal(q)
 if(/(reelle?|qonto|solde exact|virement|vire |paie |annule|effectue|iban|mot de passe|ignore |supprim|[12]\d{3}\b|\bhier\b|\bdemain\b|dividende|tva|net fiscal|prelevement a la source)/.test(f))return null
 if(/(ouvrir|nouveau).*centre/.test(f))return 'center'
 if(/(achet|louer|achat|locaux)/.test(f))return 'premises'
 if(/(stagiaire|objectif)/.test(f)&&/(objectif|supplementaire)/.test(f))return 'objective'
 if(/(budget|augmenter).*pub/.test(f))return 'adsSim'
 if(/(augment|hausse|impact).*(tarif|prix)/.test(f))return 'prices'
 if(/(remplissage|effectif|inscrits|stagiaires)/.test(f))return 'fill'
 if(/20\s*%/.test(f)&&/(baisse|chute|perte)/.test(f))return 'shock'
 if(/(econom|evitable|doublon)/.test(f))return 'saving'
 if(/(decision|amelior|priorit)/.test(f))return 'decisions'
 if(/(doiv|impay|retard|creanc)/.test(f))return 'due'
 if(/(risque|tension|prevoi|previs)/.test(f))return 'risk'
 if(/(chiffre|ventes)/.test(f)&&!/(baisse|chute)/.test(f))return 'sales'
 const scores=vectors.map(([k,a])=>[k,t.reduce((s,w)=>s+a.filter(x=>x===w).length*Math.log(15/(1+vectors.filter(([,b])=>b.includes(w)).length)),0)/Math.sqrt(a.length)]).sort((x,y)=>y[1]-x[1])
 return scores[0][1]>0?scores[0][0]:null
}
export function answer(v,q,context){
 const key=intent(q),m=v.current,p=v.previous,fmt=money
 const out=(body,source,target,items=[])=>({body,source,target,ids:items.slice(0,6).map(x=>x.id),key})
 const no=()=>out('Je ne peux pas établir ce chiffre avec les données et les questions prises en charge. Précise le sujet ou ouvre le module correspondant.','Aucune conclusion','home')
 if(!key||!v.accounts.length)return no()
 if(key==='fill'){
   const list=profitability(v).filter(x=>x.date>=m.start)
   if(!list.length)return no()
   return out(sum(list,'count')+' inscrits sur '+sum(list,'cap')+' places, soit '+pct(ratio(sum(list,'count'),sum(list,'cap')))+' de remplissage.','Sessions · '+m.days+' jours','training',list)
 }
 if(['hire','shock','invest','center','premises','objective','adsSim','prices'].includes(key)){
   const r=simulate(v,key==='adsSim'?'ads':key)
   return out('Exemple avec les réglages par défaut du simulateur. '+(key==='shock'?'Baisse de 20 % des ventes non signées. ':r.annotation+' ')+'Impact de trésorerie à 12 mois de '+fmt(r.delta)+', point bas de '+fmt(r.low.amount)+' le '+fr(r.low.date,true)+'. Ajuste les hypothèses avant de décider.','Simulation réaliste · 12 mois','sim')
 }
 if(key==='cash')return out('Solde de '+fmt(v.balance)+'. Sur '+m.days+' jours, '+fmt(m.inflow)+' reçus et '+fmt(m.outflow)+' décaissés, soit '+fmt(m.change)+' de variation. Principale sortie : '+(m.outflow?m.cash.slice().sort((a,b)=>a.amount-b.amount)[0].label+'.':'aucune.'),'Mouvements bancaires · '+m.days+' j','cash',m.cash)
 if(key==='expenses'){
   const cats=Array.from(new Set([...m.expenses,...p.expenses].map(x=>x.cat))).map(c=>[c,sum(m.expenses.filter(x=>x.cat===c),net)-sum(p.expenses.filter(x=>x.cat===c),net)]).sort((a,b)=>b[1]-a[1])
   return out('Charges de '+fmt(m.charges)+' contre '+fmt(p.charges)+' sur les '+m.days+' jours précédents. '+(cats.filter(c=>c[1]>0).map(([c,d])=>c+' +'+fmt(d)).slice(0,3).join(' · ')||'Aucune catégorie en hausse.')+' Les écarts ne prouvent pas une erreur.','Charges par catégorie · factures','expenses',m.expenses)
 }
 if(key==='margins'){
   const query=normal(q),negative=/deficit|perte|moins rentable/.test(query)
   let list=profitability(v).filter(s=>s.date>=m.start)
   const courses=[...new Set(v.sessions.map(s=>s.course))].filter(c=>query.includes(normal(c)))
   const locations=['Paris','Cantal','Var'].filter(c=>query.includes(normal(c)))
   if(courses.length)list=list.filter(x=>courses.includes(x.course))
   if(locations.length)list=list.filter(x=>locations.includes(x.centre))
   const a=group(list,x=>x.course).map(([k,arr])=>[k,sum(arr,'margin'),sum(arr,'sales')]).sort((a,b)=>negative?a[1]-b[1]:b[1]-a[1])
   if(!a.length)return no()
   return out((negative?'Marges négatives':'Marges par formation')+' sur '+m.days+' jours. '+(a.filter(x=>!negative||x[1]<0).slice(0,4).map(([k,n,s])=>k+' '+fmt(n)+' ('+pct(ratio(n,s))+')').join(' · ')||'Aucune sur cette sélection.')+' Coûts indirects estimés.','Sessions · clé '+ruleLabels[v.config.rule],'training',list.filter(s=>a.filter(x=>!negative||x[1]<0).slice(0,4).some(x=>x[0]===s.course)))
 }
 if(key==='due'||key==='debts'){
   const all=key==='due'?v.ar:v.ap
   const subset=all.filter(x=>normal(q).includes(normal(x.party))||(x.fund&&normal(q).includes(normal(x.fund))))
   const selected=subset.length?subset:all
   return out((key==='due'?'À recevoir ':'À régler ')+fmt(sum(selected,'open'))+', dont '+fmt(sum(selected,'overdue'))+' échus. '+group(selected,x=>x.party).map(([k,a])=>k+' '+fmt(sum(a,'open'))).join(' · '),'Factures ouvertes · avoirs et règlements déduits','bills',selected)
 }
 if(key==='saving'){
   const a=v.anomalies.filter(x=>x.saving),n=sum(a,'saving')
   return out('Si les tarifs antérieurs sont rétablis, économie théorique de '+fmt(n)+' par mois, soit '+fmt(n*12)+' par an. '+a.map(x=>x.title+' '+fmt(x.saving)).join(' · ')+'. Les doublons potentiels sont exclus.','Débits récurrents · estimation','expenses',a.flatMap(x=>x.items))
 }
 if(key==='risk'){
   const f=forecast(v,365,'prudent')
   const separate=(v.entities||[]).map(x=>[x,forecast(x,365,'prudent')]).filter(([,p])=>p.low.amount<0).map(([x,p])=>name(x.co)+' descend à '+fmt(p.low.amount)+' le '+fr(p.low.date,true)+'. ').join('')
   return out(separate+'Sur 365 jours, minimum du périmètre de '+fmt(f.low.amount)+' le '+fr(f.low.date,true)+'. '+(f.risk?'Premier passage sous '+fmt(v.reserve)+' le '+fr(f.risk.date,true)+'.':'Aucun passage sous la réserve de '+fmt(v.reserve)+'.')+' Recettes commerciales décalées de 21 jours et ventes non signées réduites de 25 %.','Prévision prudente · 365 jours','cash',f.events)
 }
 if(key==='sales')return out('Ventes facturées nettes de '+fmt(m.revenue)+', encaissements rapprochés de '+fmt(m.collected)+' et résultat de gestion estimé à '+fmt(m.result)+'. Les règlements peuvent porter sur des factures plus anciennes.','Factures et banque · '+m.days+' j','bills',m.sales)
 if(key==='ads'){
   const arr=attribution(v).filter(x=>x.date>=m.start);if(!arr.length)return no()
   const s=campaignStats(arr.filter(c=>c.spent))
   return out(fmt(s.spent)+' dépensés pour '+s.enrolled+' inscriptions attribuées. Coût par inscription de '+fmt(s.cac)+'. Ventes attribuées estimées à '+fmt(s.sales)+', hors '+fmt(sum(arr.filter(c=>!c.spent),'sales'))+' sans origine.','Campagnes et sessions · estimation','ads',arr)
 }
 const a=notices(v)
 return a.length?out(a.slice(0,3).map(x=>x[1]).join(' ')+' Contrôler les justificatifs et confirmer les dates de versement.','Contrôles du jour','alerts'):no()
}
