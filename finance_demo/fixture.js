// Grand livre 100 % synthétique. Tous les montants sont en centimes EUR.
import {add,months,day,split,byId,round} from './base.js'
export const courses=[
 ['APS',1650,175,5100,165],['A3P',4050,320,13100,385],['DESP',3980,240,7900,305],
 ['SSIAP 1',1190,70,3220,160],['SSIAP 2',1320,77,3160,180],['SSIAP 3',3550,216,8500,370],
 ['VTC',1550,95,3550,280],['BTS MOS',2360,160,6750,195],['Bachelor DMS',3300,215,8750,240],
 ['TP FPA',3250,196,7860,325],['Alternance',2750,182,7800,225],['BTS MCO',2310,156,5200,170]
]
const centres=['Var','Paris','Cantal']
export function demo(today=day()){
 const db={today,demo:true,accounts:[],invoices:[],bank:[],sessions:[],campaigns:[],plan:[]}
 const date=i=>add(today,i)
 for(const [co,opening] of [['ia',9273456],['ig',3568100],['sci',1882750]]){
   db.accounts.push({co,id:'CP-'+co.toUpperCase(),amount:opening,asOf:today})
 }
 let seq=5000,tx=10000,pl=1000
 function movement(co,when,amount,label,cat,extra={}){
   const b={id:'M'+(++tx),co,date:date(when),amount,label,cat,proof:true,...extra}
   db.bank.push(b); return b
 }
 function invoice(co,kind,offset,eur,party,cat,opts={}){
   const {paid=1,lag=0,due=15,credit=0,partial=false,...rest}=opts
   const amount=round(eur*100),net=amount-round(credit*100),id=(kind==='in'?'FV-':'FA-')+(++seq)
   const f={id,co,kind,party,cat,date:date(offset),amount,credit:round(credit*100),due:date(offset+due),...rest,terms:[]}
   if(credit)f.creditId='AV-'+seq
   if(partial){for(const [i,value] of split(net,[1,1]).entries()) f.terms.push({date:date(offset+due+i*17),amount:value})}
   else f.terms.push({date:f.due,amount:net})
   if(paid&&offset+lag<=0)movement(co,offset+lag,round(net*paid)*(kind==='in'?1:-1),party,cat,{ref:id,internal:opts.internal,link:opts.link,proof:opts.proof!==false})
   db.invoices.push(f);return f
 }
 function pair(co,other,offset,eur,cat,key){
   const link='IG-'+key
   invoice(co,'out',offset,eur,byId(other).short,cat,{fixed:true,pool:true,internal:other,link})
   invoice(other,'in',offset,eur,byId(co).short,cat,{internal:co,link})
 }
 function plan(co,offset,eur,label,cat,extra={}){
   db.plan.push({id:'P'+(++pl),co,date:typeof offset==='number'?date(offset):offset,amount:round(eur*100),label,cat,...extra})
 }
 for(let m=0;m<25;m++){
   const k=-30*m, old=m>=2
   for(let j=0;j<3;j++){
     const n=m*3+j, type=[0,1,3,2,6,9,10,7,5,8,4,11][n%12]
     const [course,price,hours,fee,exam]=courses[type]
     const centre=centres[(m+2*j+Math.floor(m/4))%3],cap=course.startsWith('BTS')?18:12
     const count=([11,9,5,8,10,9,8,13,6,10,7,12][n%12]+Math.floor(m/4)%3-1)
     const id='S-'+(320-n),t=k-[2,12,22][j],total=price*count
     db.sessions.push({co:'ia',id,centre,course,hours,cap,count,date:date(t),price:price*100})
     const funds=[['OPCO Atlas','OPCO'],['Caisse des Dépôts','CPF'],['France Travail','France Travail'],['Ville de Belrive','Chorus Pro'],['Hôtel Méridien Est','Client'],['AKTO','OPCO'],['Société Alizé','Client']]
     const a=n===0?3:n===1?5:n===2?2:n===3?0:n%funds.length
     const b=n===0?1:n===1?4:n===2?6:(a+2)%7
     const [x,y]=split(total,[6,4])
     for(const [ix,amount,z] of [[a,x,0],[b,y,1]]){
       const [party,fund]=funds[ix],unpaid=n<6&&(!z||n===0||n===2),partial=n===2&&!z
       const lag=unpaid?2:Math.min(-t,5+(n*7+z*11)%24)
       invoice('ia','in',t,amount,party,'Formations',{session:id,fund,lag,paid:partial?.5:unpaid?0:1,partial,due:partial?12:ix===3?30:21,credit:n===1&&z?150:0,deposit:ix===3?date(t+1):null})
     }
     const direct=(value,title,cat,fixed=true,other={})=>invoice('ia','out',t,value,title,cat,{session:id,fixed,...other})
     direct(fee,'Collectif Formation '+centre,'Formateurs',true,{paid:n===0?0:1,due:10,lag:n===0?0:2})
     direct(exam*count,'Jury '+course,'Examen et certification',false,{paid:n===1?0:1,due:10})
     direct(centre==='Paris'?1580:centre==='Cantal'?510:660,'Espaces '+centre,'Location et fonctionnement')
     direct(count*48,'Bureau des admissions','Administration',false)
     direct(count*23,'Atelier pédagogique','Supports',false,{proof:n!==2})
     direct(count*61,'Orientation Pro','Acquisition hors publicité',false)
     const nbGoogle=Math.floor(count*.5),nbMeta=n%4===2?0:Math.floor(count*.3)
     for(const [channel,spent,leads,enrolled] of [['Google Ads',775+(n*97%860),41+(n*11%90),nbGoogle],['Meta Ads',450+(n*175%550),33+(n*5%32),nbMeta],['Non attribué',0,0,count-nbGoogle-nbMeta]]){
       const uid='C'+id.slice(2)+'-'+channel[0]
       db.campaigns.push({id:uid,co:'ia',date:date(t),course,centre,session:id,channel,spent:spent*100,leads,enrolled})
       if(spent)direct(spent,channel,'Publicité',true,{campaign:uid})
     }
   }
   const fixed=(co,off,eur,label,cat,opts={})=>invoice(co,'out',k+off,eur,label,cat,{fixed:true,pool:co==='ia',...opts})
   fixed('ia',-15,10100+(m%3)*400,'Équipe pédagogique','Salaires')
   fixed('ia',-10,4260,'Organismes sociaux','Cotisations')
   fixed('ia',-14,720,'Compta Conseils','Honoraires')
   fixed('ia',-8,old?149:204,'Cloud Studio','Logiciels')
   fixed('ia',-5,old?380:462,'Télécom Pro','Télécom')
   fixed('ia',-11,m===0?1890:290,'Bureautique Sud','Fournitures',{proof:m!==0})
   fixed('ia',-24,770,'Service des impôts','Fiscalité')
   if(m===0)fixed('ia',-8,204,'Cloud Studio','Logiciels',{proof:false})
   pair('ia','sci',k-17,3220,'Loyer','L'+m)
   pair('ia','ig',k-21,2350,'Gestion','G'+m)
   fixed('ig',-7,850,'Cabinet Conseil','Honoraires')
   fixed('ig',-28,1180,'Direction','Salaires')
   fixed('sci',-20,465,'Régie du Parc','Entretien')
   fixed('sci',-9,410,'Banque du Parc','Intérêts')
   movement('sci',k-9,-175000,'Banque du Parc','Capital emprunt',{cashOnly:true})
   invoice('sci','in',k-6,920,'Atelier du Sud','Location',{lag:1})
   if(!m)movement('ia',-1,-485000,'Matériel numérique','Investissement',{cashOnly:true})
 }
 // Amortissements exclus du modèle simplifié, le capital emprunté reste un flux de caisse.
 for(let m=0;m<13;m++){
   const at=n=>months(date(n),m)
   const cost=(n,eur,label,cat)=>plan('ia',at(n),-eur,label,cat)
   cost(4,2400,'Locations de salles','Loyer')
   cost(9,4480,'URSSAF et caisses','Cotisations')
   cost(12,17850,'Prestations pédagogiques','Formateurs')
   cost(16,m===0?14250:1250,'Acompte fiscal','Fiscalité')
   cost(20,10300,'Paie prévisionnelle','Salaires')
   cost(23,5350,'Jury et supports','Examens')
   cost(6,3680,'Acquisition et annonces','Publicité')
   cost(25,3510,'Assurances, frais et logiciels','Fonctionnement')
   plan('ig',at(5),-2100,'Gestion et direction','Salaires')
   plan('sci',at(7),-2160,'Mensualité crédit','Emprunt',{capital:175000})
   plan('sci',at(13),-500,'Maintenance','Entretien')
   plan('sci',at(18),920,'Atelier du Sud','Location')
   for(const [other,amt,n,cat] of [['sci',3220,2,'Loyer'],['ig',2350,8,'Gestion']]){
     const link='PI-'+other+m
     plan('ia',at(n),-amt,byId(other).short,cat,{internal:other,link})
     plan(other,at(n),amt,'Intégrale Academy',cat,{internal:'ia',link})
   }
   for(const [n,fund,eur] of [[10,'CPF',16100],[19,'OPCO',22800],[27,'France Travail',15500]]){
     plan('ia',at(n),eur*(m===7?.65:m%3===2?1.12:1),'Session '+courses[(n+m)%12][0]+' · '+fund,'Vente future',{sales:true,contract:m===0,fund})
   }
 }
 plan('ia',43,-28000,'Équipement d’un plateau','Investissement',{capital:2800000})
 return db
}
