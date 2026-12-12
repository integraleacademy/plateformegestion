import {money,fr,name} from './base.js'
const clean=t=>String(t??'').replace(/[\u00a0\u202f]/g,' ').replace(/[’‘]/g,"'").replace(/[—–−]/g,'-').replace(/œ/g,'oe').replace(/•/g,'·')
const safe=t=>clean(t).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/[\x00-\x08\x0b\x0c\x0e-\x1f]/g,'')
const enc=new TextEncoder()
function crc32(buf){
 let n=-1
 for(const x of buf){n^=x;for(let j=0;j<8;j++)n=(n>>>1)^(n&1?0xedb88320:0)}
 return (n^-1)>>>0
}
function zip(files){
 const local=[],central=[]
 const u16=n=>[n&255,n>>>8&255],u32=n=>[...u16(n),...u16(n>>>16)]
 let size=0
 for(const [key,xml] of Object.entries(files)){
  const file=enc.encode(key),b=enc.encode(xml)
  const data=[20,0,0,0,0,0,0,0,33,0,...u32(crc32(b)),...u32(b.length),...u32(b.length),...u16(file.length),0,0]
  const header=new Uint8Array([80,75,3,4,...data,...file])
  local.push(header,b);central.push(80,75,1,2,20,0,...data,0,0,0,0,0,0,0,0,0,0,...u32(size),...file);size+=header.length+b.length
 }
 const count=local.length/2,end=[80,75,5,6,0,0,0,0,...u16(count),...u16(count),...u32(central.length),...u32(size),0,0]
 const out=new Uint8Array(size+central.length+end.length)
 let at=0;for(const b of [...local,central,end]){out.set(b,at);at+=b.length}return out
}
export function workbook(r){
 const tabs={
  'Synthèse':[['INDICATEUR','EUR','ORIGINE'],...r.items.map(([t,n,d])=>[t,n/100,d])],
  'Comptes':[['Société','Solde EUR','Référence'],...r.accounts.map(x=>[name(x.co),x.amount/100,x.id])],
  'Banque':[['Date','Société','Opération','Référence','Catégorie','EUR','Pièce'],...r.cash.map(x=>[x.date,name(x.co),x.label,x.id,x.cat,x.amount/100,x.ref||''])],
  'Impayés':[['Facture','Tiers','Échéance','Total EUR','Avoir EUR','Payé EUR','Ouvert EUR','Échu EUR'],...r.late.map(x=>[x.id,x.party,x.next,x.amount/100,x.credit/100,x.paid/100,x.open/100,x.overdue/100])],
  'Échéances':[['Date prévue','Libellé','Source','Référence','EUR'],...r.events.map(x=>[x.date,x.label,x.source,x.id,x.amount/100])],
  'Contrôles':[['Type','Élément','Observation'],...r.anomalies,...r.alert.map(([a,b])=>['Alerte',a,b]),...r.actions.map(a=>['Décision','À valider',a])]
 }
 const names=Object.keys(tabs),ns='http://schemas.openxmlformats.org/',sheet=ns+'spreadsheetml/2006/main',rel=ns+'officeDocument/2006/relationships',rels=ns+'package/2006/relationships'
 const mime='application/vnd.openxmlformats-officedocument.spreadsheetml.'
 const files={
 '[Content_Types].xml':'<Types xmlns="'+ns+'package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="'+mime+'sheet.main+xml"/><Override PartName="/xl/styles.xml" ContentType="'+mime+'styles+xml"/>'+names.map((k,i)=>'<Override PartName="/xl/worksheets/sheet'+(i+1)+'.xml" ContentType="'+mime+'worksheet+xml"/>').join('')+'</Types>',
 '_rels/.rels':'<Relationships xmlns="'+rels+'"><Relationship Id="rId1" Type="'+rel+'/officeDocument" Target="xl/workbook.xml"/></Relationships>',
 'xl/workbook.xml':'<workbook xmlns="'+sheet+'" xmlns:r="'+rel+'"><sheets>'+names.map((k,i)=>'<sheet name="'+safe(k)+'" sheetId="'+(i+1)+'" r:id="rId'+(i+1)+'"/>').join('')+'</sheets></workbook>',
 'xl/_rels/workbook.xml.rels':'<Relationships xmlns="'+rels+'">'+names.map((k,i)=>'<Relationship Id="rId'+(i+1)+'" Type="'+rel+'/worksheet" Target="worksheets/sheet'+(i+1)+'.xml"/>').join('')+'<Relationship Id="styles" Type="'+rel+'/styles" Target="styles.xml"/></Relationships>',
 'xl/styles.xml':'<styleSheet xmlns="'+sheet+'"><fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><color rgb="FFFFFFFF"/><sz val="11"/><name val="Calibri"/></font></fonts><fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF112740"/></patternFill></fill></fills><borders count="1"><border/></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="3"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFill="1" applyFont="1"/><xf numFmtId="4" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>'}
 names.forEach((k,i)=>{
  const data=tabs[k],a=[['DÉMO · Données fictives',r.scope,r.start+' au '+r.end,'Arrêté au '+r.today],...data]
  files['xl/worksheets/sheet'+(i+1)+'.xml']='<worksheet xmlns="'+sheet+'"><sheetViews><sheetView workbookViewId="0"><pane ySplit="2" topLeftCell="A3" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews><cols>'+Array.from({length:Math.max(data[0].length,4)},(_,j)=>'<col min="'+(j+1)+'" max="'+(j+1)+'" width="'+(j===2&&i===5?120:j<=3?36:24)+'" customWidth="1"/>').join('')+'</cols><sheetData>'+a.map((row,z)=>'<row r="'+(z+1)+'" ht="21" customHeight="1">'+row.map((x,j)=>'<c r="'+String.fromCharCode(65+j)+(z+1)+'" '+(typeof x==='number'?'s="2"><v>'+x+'</v>':'t="inlineStr" s="'+(z<2?1:0)+'"><is><t>'+safe(x)+'</t></is>')+'</c>').join('')+'</row>').join('')+'</sheetData><autoFilter ref="A2:'+String.fromCharCode(64+data[0].length)+a.length+'"/></worksheet>'
 })
 return zip(files)
}
const win=t=>clean(t).replace(/€/g,'\x80').replace(/[^\x20-\xff]/g,'?').replace(/([\\()])/g,'\\$1')
export function pdf(r){
 const pages=[];let y,ops
 const ink='.06 .14 .24',grey='.29 .36 .46',gold='.98 .79 .36',white='1 1 1'
 const text=(x,y,t,size=10,b=false,c=ink)=>{ops+=c+' rg BT /F'+(b?'2':'1')+' '+size+' Tf '+x+' '+y+' Td ('+win(t)+') Tj ET\n'}
 const rect=(x,y,w,h,c)=>{ops+=c+' rg '+x+' '+y+' '+w+' '+h+' re f\n'}
 function page(){
   if(ops)pages.push(ops);ops='';y=705
   rect(0,738,595,104,ink);rect(36,786,4,30,gold)
   text(52,803,'INTÉGRALE   /   FINANCE',11,true,gold);text(52,777,'Rapport de direction',21,true,white)
   text(52,754,r.scope+'   |   '+fr(r.start,true)+(r.start!==r.end?' - '+fr(r.end,true):''),10,false,white)
   text(412,805,'DONNÉES FICTIVES',11,true,gold)
   rect(36,40,523,1,'.86 .89 .92');text(36,23,'Démonstration   /   Soldes au '+fr(r.today,true)+'   /   Montants en EUR',9,false,grey)
   text(517,23,'P. '+(pages.length+1),9,true)
 }
 const fit=h=>{if(y-h<48)page()}
 function section(title){fit(61);text(36,y,title,14,true);y-=23}
 function row(a,b,c='',alt=0){fit(21);if(alt%2===0)rect(36,y-6,523,20,'.95 .97 .99');text(43,y,a,10);text(278,y,b,9,false,grey);text(447,y,c,10,true);y-=21}
 function lines(t){
   let buf=''
   for(const w of clean(t).split(' ')){if((buf+w).length>87){fit(16);text(40,y,buf,10,false,grey);y-=15;buf=''}buf+=w+' '}
   fit(18);text(40,y,buf,10,false,grey);y-=20
 }
 page();section('Banques et indicateurs')
 r.accounts.forEach((x,i)=>row(name(x.co),x.id,money(x.amount,2),i))
 r.items.forEach(([a,x,c],i)=>row(a,c,money(x,2),i+r.accounts.length));y-=14
 section('Décisions à examiner');r.actions.forEach(x=>lines('- '+x));y-=7
 section('Risques et alertes');if(!r.alert.length)lines('Aucune alerte calculée.');r.alert.forEach(([a,b])=>lines(a+' - '+b))
 page();section('Factures échues et montants en retard');if(!r.late.length)lines('Aucune échéance client en retard.')
 r.late.forEach((x,i)=>row(x.id+'   '+x.party,fr(x.next,true),money(x.overdue,2),i));y-=15
 section('Échéances prévues à sept jours');if(!r.events.length)lines('Aucune échéance prévue.')
 r.events.forEach((x,i)=>row(fr(x.date)+'   '+x.label,x.source,money(x.amount,2),i));y-=15
 section('Contrôles et anomalies');if(!r.anomalies.length)lines('Aucun signal détecté.')
 r.anomalies.forEach(([a,b,c])=>lines(a+' - '+b+'. '+c));y-=15
 section('Dépenses importantes');if(!r.large.length)lines('Aucune dépense au-dessus du seuil choisi.')
 r.large.forEach((x,i)=>row(fr(x.date,true)+'   '+x.label,x.id,money(x.amount,2),i));y-=15
 section('Mouvements de la période');if(!r.cash.length)lines('Aucun mouvement sur la période.')
 r.cash.forEach((x,i)=>{if(y<72){page();section('Mouvements de la période (suite)')}row(fr(x.date,true)+'   '+x.label,x.id+'   '+name(x.co),money(x.amount,2),i)})
 pages.push(ops)
 const entries=['<< /Type /Catalog /Pages 2 0 R >>','<< /Type /Pages /Count '+pages.length+' /Kids ['+pages.map((_,i)=>5+2*i+' 0 R').join(' ')+'] >>',...['Helvetica','Helvetica-Bold'].map(f=>'<< /Type /Font /Subtype /Type1 /BaseFont /'+f+' /Encoding /WinAnsiEncoding >>')]
 pages.forEach((stream,i)=>{entries.push('<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents '+(6+2*i)+' 0 R >>','<< /Length '+stream.length+' >>\nstream\n'+stream+'endstream')})
 let data='%PDF-1.4\n',offsets=[]
 entries.forEach((x,i)=>{offsets.push(data.length);data+=i+1+' 0 obj\n'+x+'\nendobj\n'})
 const pos=data.length;data+='xref\n0 '+(entries.length+1)+'\n0000000000 65535 f \n'+offsets.map(n=>(''+n).padStart(10,'0')+' 00000 n \n').join('')+'trailer\n<< /Size '+(entries.length+1)+' /Root 1 0 R >>\nstartxref\n'+pos+'\n%%EOF'
 return Uint8Array.from(data,c=>c.charCodeAt(0))
}
export function download(r,type){
 const a=document.createElement('a')
 a.href=URL.createObjectURL(new Blob([type==='pdf'?pdf(r):workbook(r)],{type:type==='pdf'?'application/pdf':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}))
 a.download='Integrale-Finance-DEMO-'+r.scope.replaceAll(' ','-')+'-'+r.period+'-'+r.today+'.'+type
 document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(a.href),60000)
}
