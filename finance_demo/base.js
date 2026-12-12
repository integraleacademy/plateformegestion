export const companies=[
 {id:'ia',short:'Intégrale Academy',name:'Intégrale Sécurité Formations',form:'SAS',siren:'840899884',color:'#2974e8',limit:3000000,note:'Enseigne Intégrale Academy. Le CFA et les centres partagent la même unité légale dans cet exemple.'},
 {id:'ig',short:'Intégrale Group',name:'Intégrale Group',form:'SAS',siren:'989785068',color:'#20ad91',limit:600000,note:'Holding. Les pourcentages de détention restent à valider.'},
 {id:'sci',short:'Intégrale Développement',name:'Intégrale Développement',form:'SCI',siren:'990743866',color:'#edb640',limit:400000,note:'Gérant et associé identifié, Intégrale Group. Les locaux et loyers sont fictifs.'},
 {id:'isp',short:'Intégrale Sécurité Privée',name:'ISP Intégrale Sécurité Privée',form:'SASU',siren:'840744734',color:'#9b87cf',off:true,note:'Mention de dissolution au 08/02/2024. Contrôler le dernier extrait RNE et les opérations de liquidation.'},
 {id:'ag',short:'Agence Intégrale',name:'Agence Intégrale',form:'SARL',siren:'818056426',color:'#ed8862',off:true,note:'Mention de dissolution au 07/08/2025. Statut de liquidation à vérifier.'},
 {id:'inv',short:'Intégrale Investissements',name:'Intégrale Investissements',form:'SCI',siren:'104718838',color:'#a7b3c2',off:true,note:'Structure supplémentaire repérée, périmètre et détention à valider.'}
]
export const active=companies.filter(c=>!c.off).map(c=>c.id)
export const byId=id=>companies.find(c=>c.id===id)
export const name=id=>id==='all'?'Groupe consolidé':byId(id)?.short
export const sum=(arr,key='amount')=>arr.reduce((s,v)=>s+(typeof key==='function'?key(v):v[key]),0)
export const ratio=(n,d)=>d?n/d:null
export const round=Math.round
export function day(date=new Date()){return new Intl.DateTimeFormat('sv-SE',{timeZone:'Europe/Paris'}).format(date)}
export const add=(date,n)=>new Date(Date.parse(date)+86400000*n).toISOString().slice(0,10)
export const diff=(a,b)=>Math.round((Date.parse(a)-Date.parse(b))/86400000)
export function months(date,n){
 const d=new Date(date);let target=d.getUTCMonth()+n;d.setUTCMonth(target,1)
 d.setUTCDate(Math.min(+date.slice(-2),new Date(Date.UTC(d.getUTCFullYear(),d.getUTCMonth()+1,0)).getUTCDate()))
 return d.toISOString().slice(0,10)
}
export const fr=(d,full=false)=>new Date(d).toLocaleDateString('fr-FR',{day:'2-digit',month:'short',year:full?'numeric':undefined,timeZone:'UTC'}).replace('.','')
export const money=(n,dec=0)=>n==null?'—':(n/100).toLocaleString('fr-FR',{style:'currency',currency:'EUR',minimumFractionDigits:dec,maximumFractionDigits:dec})
export const pct=(n,d=1)=>n==null?'—':(100*n).toLocaleString('fr-FR',{maximumFractionDigits:d})+' %'
export const group=(arr,fn)=>{const a=new Map();for(const x of arr){const k=fn(x);if(!a.has(k))a.set(k,[]);a.get(k).push(x)}return [...a]}
export const normal=s=>String(s).normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase().trim()
export const byDate=(a,b)=>a.date.localeCompare(b.date)||a.id.localeCompare(b.id)
export const ruleLabels={trainees:'Effectifs',sales:'Chiffre d’affaires',hours:'Heures de cours',equal:'Parts égales'}
export const scenarioNames={prudent:'Prudent',base:'Réaliste',haut:'Optimiste'}
export const horizons={'7':'7 jours','30':'30 jours','90':'90 jours','91':'13 semaines','6m':'6 mois','12m':'12 mois'}
export const duration=(date,h)=>h==='6m'||h==='12m'?diff(months(date,parseInt(h)),date):Number(h)
export const plans={prudent:{delay:21,rate:75},base:{delay:0,rate:100},haut:{delay:-5,rate:110}}
export const defaultSettings={rule:'trainees',reserve:40000,budget:55000,large:3500,maxCAC:350}
export function split(total,weights){
 const n=weights.reduce((x,y)=>x+y,0);if(!n)return weights.map(()=>0)
 let acc=0,used=0;return weights.map(w=>{acc+=w;const goal=round(acc*total/n),share=goal-used;used=goal;return share})
}
