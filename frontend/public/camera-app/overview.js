'use strict';
/* ===== 总览图：核心交换机、各台 EVS 和监控平台怎么连，点 EVS 看、加、改它下面的摄像头（用户 2026-12-24） =====
   接在 app.js 后面加载，和区域图用同一份数据：
   - 摄像头属于哪台 EVS = 摄像头节点的 srv（服务器地址）和 chNo（通道号），这里改了，区域图和 Excel 跟着变。
   - 总览图上的设备是带 net 的节点：areaSlot 且没有 area，所以区域图、CAD、Excel、数据检查都不会算进去。
     net 种类；netIp 地址；netTo 接在哪台交换机（空 = 核心交换机）；netPort 上联端口；netPort2 本机端口；netCable 线缆；netZone / En / Sr 位置。
   - 数据里出现了还没登记的 EVS 地址，也会自动画出来。真实地址只在数据库里，不写进代码。 */
Object.assign(copy,{
 ovTab:['总览图','Overview','Pregled'],ovMapTab:['区域图','Area map','Mapa oblasti'],ovViews:['切换总览图和区域图','Switch between overview and area map','Izbor pregleda ili mape oblasti'],
 ovCount:['EVS {e} 台 · 摄像头 {c} 路','{e} EVS · {c} cameras','EVS: {e} · kamere: {c}'],
 ovHint:['点一台 EVS，查看和修改它下面的摄像头。','Click an EVS to view and edit its cameras.','Kliknite na EVS za pregled i izmenu njegovih kamera.'],
 ovCams:['路','cams','kam.'],ovItems:['个','IPs','IP'],
 ovNone:['未归属 EVS','No EVS','Bez EVS-a'],ovNoneSub:['点开逐个指定','Open to assign','Otvorite za dodelu'],
 ovNoneHelp:['这些 IP 还不知道录在哪台 EVS 上。勾选后点“改到 EVS…”，或点开一行逐个填写。','It is not known which EVS records these IPs. Tick them and use “Move to EVS…”, or open a row.','Nije poznato koji EVS snima ove IP adrese. Označite ih i izaberite „Premesti na EVS…“ ili otvorite red.'],
 ovCore:['核心交换机','Core switch','Glavni svič'],ovSel:['当前选中 · {k}','Selected · {k}','Izabrano · {k}'],
 ovKindEvs:['EVS','EVS','EVS'],ovKindCore:['核心交换机','Core switch','Glavni svič'],ovKindPlatform:['监控平台','Surveillance platform','Platforma za nadzor'],ovKindSwitch:['交换机','Switch','Svič'],ovKindDecoder:['解码器','Decoder','Dekoder'],ovKindOther:['其他设备','Other device','Drugi uređaj'],
 ovUtp:['1G UTP 网线','1G UTP cable','1G UTP kabl'],ovFiber1:['1G Fiber 光纤','1G fiber','1G optika'],ovFiber10:['10G Fiber 光纤','10G fiber','10G optika'],
 ovSum:['{n} 路摄像头 · 最大通道号 {m}','{n} cameras · highest channel {m}','Kamere: {n} · najveći kanal: {m}'],ovGaps:[' · 空号 {v}',' · free {v}',' · slobodni: {v}'],
 ovAdd:['＋ 添加摄像头','＋ Add camera','＋ Dodaj kameru'],ovAddDev:['＋ 总览图设备','＋ Overview device','＋ Uređaj na pregledu'],ovPickEvs:['请先点一台 EVS，再添加摄像头','Select an EVS first','Prvo izaberite EVS'],
 ovFind:['查找 IP、名称、通道号、区域','Find IP, name, channel or area','Traži IP, naziv, kanal ili oblast'],ovEmpty:['没有符合的摄像头','No matching cameras','Nema odgovarajućih kamera'],
 ovPicked:['已选 {n} 个','{n} selected','Izabrano: {n}'],ovMove:['改到 EVS…','Move to EVS…','Premesti na EVS…'],ovPlace:['放进区域图…','Put on area map…','Stavi na mapu…'],ovClear:['取消选择','Clear','Poništi'],
 ovNoArea:['未放进区域图','Not on area map','Nije na mapi'],ovNoBox:['未分区','No area','Bez oblasti'],ovNotCam:['不是摄像头','Not a camera','Nije kamera'],ovDup:['重复 IP','Duplicate IP','Dupli IP'],
 ovGo:['在区域图中查看','Show on area map','Prikaži na mapi'],ovDel:['删除摄像头','Delete camera','Obriši kameru'],ovDelAsk:['删除 {ip}（{name}）？\n总览图、区域图和导出的 Excel 里都不再有它。','Delete {ip} ({name})?\nIt disappears from the overview, the area map and the Excel export.','Obrisati {ip} ({name})?\nNestaje sa pregleda, mape i iz Excela.'],ovDeleted:['已删除','Deleted','Obrisano'],
 ovHasKids:['下面还接着别的节点，请到区域图里处理','Other items hang below it; use the area map','Ispod su drugi čvorovi; koristite mapu oblasti'],
 ovNewTitle:['添加到 {s}','Add to {s}','Dodaj na {s}'],ovDev:['接在哪台设备（选填）','Connected device (optional)','Uređaj (opciono)'],ovDevHelp:['不选就先放进“待分配”，以后再放到区域图。','Leave empty to keep it under “Unassigned”.','Ako je prazno, ostaje u „Neraspoređeno“.'],
 ovSave:['添加','Add','Dodaj'],ovAdded:['已添加摄像头','Camera added','Kamera je dodata'],ovLinked:['图上已有这个 IP，已归到这台 EVS','This IP was already on the map; linked to this EVS','IP je već bio na mapi; dodeljen je ovom EVS-u'],ovTaken:['这个 IP 已属于 {s}','This IP already belongs to {s}','Ova IP adresa već pripada: {s}'],ovNet:['这个地址是总览图上的设备','This address is an overview device','Ova adresa je uređaj na pregledu'],
 ovMoveTitle:['改到另一台 EVS','Move to another EVS','Premeštanje na drugi EVS'],ovMoveHelp:['通道号在新 EVS 上没人用就保留，已占用的自动换成下一个号，可以改。这里只改记录，EVS 设备本身要另外设置。','Channels are kept when free on the new EVS, otherwise the next number is used; you can change them. This only changes the records, not the EVS itself.','Kanal ostaje ako je slobodan na novom EVS-u, inače se uzima sledeći broj; možete ga promeniti. Menja se samo evidencija, ne i sam EVS.'],
 ovTarget:['目标 EVS','Target EVS','Odredišni EVS'],ovOldCh:['原通道','Old channel','Stari kanal'],ovNewCh:['新通道','New channel','Novi kanal'],ovMoveGo:['确认修改','Confirm','Potvrdi'],ovMoved:['已改到 {s}','Moved to {s}','Premešteno na {s}'],ovHeld:['名称待核对，请点开这一行先核对','Name to be confirmed first; open the row','Prvo potvrdite naziv; otvorite red'],ovNoTarget:['没有别的 EVS 可选','No other EVS available','Nema drugog EVS-a'],
 ovName:['名称','Name','Naziv'],ovInfo:['设备和接线信息','Device and cabling','Uređaj i kabliranje'],ovKind:['种类','Type','Vrsta'],ovIp:['IP 地址','IP address','IP adresa'],ovTo:['连接到','Connected to','Povezano na'],ovPort:['上联设备端口','Port on uplink device','Port na nadređenom uređaju'],ovPort2:['本机端口','Own port','Sopstveni port'],ovCable:['线缆类型','Cable type','Vrsta kabla'],ovZone:['位置','Location','Lokacija'],
 ovZoneNew:['＋ 新位置…','＋ New location…','＋ Nova lokacija…'],ovZoneAsk:['新位置的名称：','Name of the new location:','Naziv nove lokacije:'],ovUnset:['— 待填 —','— not set —','— nije uneto —'],
 ovSaved:['总览图已更新','Overview updated','Pregled je ažuriran'],ovIpUsed:['总览图上已有这个地址','This address is already on the overview','Ova adresa je već na pregledu'],
 ovIpAsk:['把 EVS 地址从 {a} 改成 {b}？\n它下面 {n} 个 IP 的服务器地址会一起改。','Change the EVS address from {a} to {b}?\nThe server address of its {n} IPs changes too.','Promeniti adresu EVS-a sa {a} na {b}?\nMenja se i adresa servera za {n} IP adresa.'],
 ovDevDel:['删除 {name}','Delete {name}','Obriši {name}'],ovDevDelAsk:['从总览图删除 {name}？','Delete {name} from the overview?','Obrisati {name} sa pregleda?'],ovDevFull:['它下面还有 {n} 个 IP，请先改到别的 EVS','It still has {n} IPs; move them first','Još ima {n} IP adresa; prvo ih premestite'],ovDevKids:['还有设备接在它上面，请先改接','Other devices are connected to it; reconnect them first','Na njega su povezani drugi uređaji; prvo ih prevežite'],
 ovNewDev:['新增总览图设备','New overview device','Novi uređaj na pregledu'],ovNeedName:['请填名称','Enter a name','Unesite naziv'],ovNeedIp:['EVS 必须填 IP 地址','An EVS needs an IP address','EVS mora imati IP adresu']
});
const ovKinds={evs:'ovKindEvs',platform:'ovKindPlatform',switch:'ovKindSwitch',decoder:'ovKindDecoder',other:'ovKindOther',core:'ovKindCore'};
const ovCables={utp:['ovUtp','1G UTP','#39434e'],fiber1:['ovFiber1','1G Fiber','#5fae3c'],fiber10:['ovFiber10','10G Fiber','#f0a800']};
let ovOn=false,ovSel=null,ovOpenIp='',ovAdding=false,ovQuery='',ovLastSel='';
const ovPick=new Set();
const ovNets=()=>data.filter(n=>n.net);
const ovCoreNode=()=>data.find(n=>n.net==='core')||{net:'core',name:copy.ovCore[0],en:copy.ovCore[1],sr:copy.ovCore[2],netIp:''};
// 登记过的 EVS，加上摄像头数据里出现、还没登记的地址
function ovEvs(){
 const list=data.filter(n=>n.net==='evs'),have=new Set(list.map(n=>n.netIp)),held=data.map(n=>n.xlHold?.srv);
 for(const ip of new Set([...camServers(),...held]))if(ip&&!have.has(ip)){have.add(ip);list.push({net:'evs',name:'EVS',en:'EVS',sr:'EVS',netIp:ip})}
 return list.sort((a,b)=>ipNum(a.netIp)-ipNum(b.netIp));
}
const ovZone=n=>n.netZone||ovCoreNode().netZone||'';
function ovZoneTitle(zone){const n=data.find(x=>x.net&&x.netZone===zone);return zone?areaTitle(zone,n?.netZoneEn,n?.netZoneSr):''}
const ovEvsName=srv=>{const n=ovEvs().find(x=>x.netIp===srv);return n?label(n)+' '+srv:srv};
// 每个 IP 一行；和数据检查、导出 Excel 用同一份整理结果。isNet：总览图上的设备（例如占一个通道的解码器），不算摄像头
let ovCache={};
function ovRows(){
 const rows=ckData();if(ovCache.rows===rows)return ovCache;
 const nets=new Set(ovNets().map(n=>n.netIp).filter(Boolean)),by=new Map();
 for(const r of rows){const k=r.srv||'';(by.get(k)||by.set(k,[]).get(k)).push(r)}
 return ovCache={rows,nets,by};
}
const ovList=srv=>ovRows().by.get(srv)||[],ovCams=srv=>ovList(srv).filter(r=>!ovRows().nets.has(r.ip));

// ---- 画图 ----
const ovSvg=document.createElementNS('http://www.w3.org/2000/svg','svg'),ovBox=el('div');ovBox.id='ovBox';ovSvg.id='ovCanvas';ovBox.append(ovSvg);svg.after(ovBox);
const ovTabs=el('div'),ovTabA=button('',()=>ovShow(true)),ovTabB=button('',()=>ovShow(false)),ovHead=el('div'),ovHelp=el('small');
ovTabs.id='ovTabs';ovTabs.setAttribute('role','group');ovTabs.append(ovTabA,ovTabB);ovHead.id='ovHead';ovHelp.id='ovHelp';
$('counts').parentElement.after(ovTabs,ovHead);document.querySelector('.board-foot').append(ovHelp);
const ovPen=document.createElement('canvas').getContext('2d');
function ovFit(text,width,font){
 ovPen.font=font+' "Segoe UI","Microsoft YaHei",sans-serif';if(ovPen.measureText(text).width<=width)return text;
 const c=[...text];while(c.length>1&&ovPen.measureText(c.join('')+'…').width>width)c.pop();return c.join('')+'…';
}
function ovDraw(){
 const out=document.createDocumentFragment(),lines=[],cards=[];
 const make=(tag,attrs,text,to=out)=>{const n=document.createElementNS('http://www.w3.org/2000/svg',tag);for(const [k,v] of Object.entries(attrs))n.setAttribute(k,v);if(text!==undefined)n.textContent=text;to.append(n);return n};
 const core=ovCoreNode(),home=core.netZone||'',nets=ovNets(),switches=nets.filter(n=>n.net==='switch'),swIds=new Set(switches.map(n=>n.id));
 const kids=id=>nets.filter(n=>!['core','switch','evs'].includes(n.net)&&n.netTo===id),direct=nets.filter(n=>!['core','switch','evs'].includes(n.net)&&!swIds.has(n.netTo));
 const evs=ovEvs(),far=[...evs,...direct].filter(n=>ovZone(n)!==home),left=evs.filter(n=>ovZone(n)===home),right=direct.filter(n=>ovZone(n)===home);
 const W=196,EX=40,CX=395,CW=160,RX=645,RW=140,ZX=832,ZW=176;
 // 别的位置（例如另一个项目）放在右侧，每个位置一个虚线框；线从核心交换机上边出去
 const zones=[...new Set(far.map(ovZone))],farAt=[];let top=30,row0=125,zoneEnd=30;
 for(const z of zones){const items=far.filter(n=>ovZone(n)===z),h=145+80*(items.length-1);make('rect',{x:ZX-18,y:top,width:ZW+36,height:h,rx:8,class:'ov-zone'});make('text',{x:ZX-4,y:top+25,class:'ov-t'},ovFit(ovZoneTitle(z)||'—',ZW,'600 14px'));
  items.forEach((n,i)=>farAt.push([n,row0=top+95+80*i]));zoneEnd=top+h;top+=h+20}
 // 核心交换机占中间几行；第一行和最后一行的 EVS 拐一个弯进上边、下边，其余走直线，所以线不会重叠或交叉
 const M=Math.max(right.length,left.length-2,1),y=r=>row0+100*r,coreTop=y(1)-25,coreEnd=y(M)+25;
 const line=(d,n)=>lines.push([d,ovCables[n.netCable]?.[2]||'#a9b4bf',ovCables[n.netCable]?'':'6 5']);
 const texts=[],tag=(x,yy,n,anchor='middle',ports=[n.netPort,n.netPort2].filter(Boolean).join(' / '))=>{
  if(ports)texts.push([x,yy-8,ports,'ov-p',anchor]);const c=ovCables[n.netCable];if(c)texts.push([x,yy+17,c[1],'ov-c ov-'+n.netCable,anchor])};
 const card=(n,x,yy,w,extra={})=>cards.push({n,x,y:yy-30,w,...extra});
 const L0=Math.floor((M+2-left.length)/2);
 left.forEach((n,i)=>{const r=L0+i,at=y(r),mid=30+CX;
  line(r===0?`M${EX+W} ${at}H${mid-8}Q${mid} ${at} ${mid} ${at+8}V${coreTop}`:r===M+1?`M${EX+W} ${at}H${mid-8}Q${mid} ${at} ${mid} ${at-8}V${coreEnd}`:`M${EX+W} ${at}H${CX}`,n);
  tag((EX+W+CX)/2,at,n);card(n,EX,at,W)});
 farAt.forEach(([n,at],k)=>{const lane=520-12*(farAt.length-1-k);line(`M${lane} ${coreTop}V${at+8}Q${lane} ${at} ${lane+8} ${at}H${ZX}`,n);tag(676,at,n);card(n,ZX,at,ZW)});
 const R0=1+Math.floor((M-right.length)/2);
 right.forEach((n,i)=>{const at=y(R0+i);line(`M${CX+CW} ${at}H${RX}`,n);tag((CX+CW+RX)/2,at,n);card(n,RX,at,RW)});
 let r=M+1,last=Math.max(M+1,L0+left.length-1);const S=switches.length,SX=450+16*(S-1),SW=Math.max(100,RW-16*(S-1));
 switches.forEach((n,j)=>{
  const at=y(r),under=kids(n.id);
  if(!j){const lane=Math.min(540,SX+70);line(`M${lane} ${coreEnd}V${at-30}`,n);if(n.netPort)texts.push([lane+9,coreEnd+17,n.netPort,'ov-p','start']);if(n.netPort2)texts.push([lane+9,coreEnd+38,n.netPort2,'ov-p','start']);
   const c=ovCables[n.netCable];if(c)texts.push([lane-9,coreEnd+27,c[1],'ov-c ov-'+n.netCable,'end'])}
  else{const lane=450+16*(S-1-j);line(`M${lane} ${coreEnd}V${at-8}Q${lane} ${at} ${lane+8} ${at}H${SX}`,n);const s=[n.netPort,n.netPort2,ovCables[n.netCable]?.[1]].filter(Boolean).join(' / ');if(s)texts.push([SX,at-37,s,'ov-p','start'])}
  card(n,SX,at,SW);
  under.forEach((k,i)=>{const to=y(r+i),from=SX+SW,lane=RX-14-9*(i-1);
   line(i?`M${from} ${at+8*i}H${lane}V${to}H${RX}`:`M${from} ${at}H${RX}`,k);
   const c=ovCables[k.netCable],p=[k.netPort,k.netPort2].filter(Boolean).join(' / ');if(!i&&c)texts.push([(from+RX)/2,at-8,c[1],'ov-c ov-'+k.netCable,'middle']);
   const s=[p,i&&c?.[1]].filter(Boolean).join(' / ');if(s)texts.push([RX+RW,to-37,s,'ov-p','end']);card(k,RX,to,RW)});
  r+=Math.max(1,under.length);last=Math.max(last,r-1)});
 const end=y(last)+55,mainTop=row0-95;
 make('rect',{x:22,y:mainTop,width:776,height:end-mainTop,rx:8,class:'ov-zone'});make('text',{x:36,y:mainTop+25,class:'ov-t'},ovZoneTitle(home));
 for(const [d,c,dash] of lines)make('path',{d,class:'ov-line',stroke:c,...(dash?{'stroke-dasharray':dash}:{})});
 for(const [x,yy,s,cls,a] of texts)make('text',{x,y:yy,class:cls,'text-anchor':a},s);
 const lost=ovCams('').length;let bottom=end;
 if(lost){const at=Math.max(zoneEnd+50,end-55);cards.push({none:true,x:ZX,y:at-30,w:ZW,num:lost});bottom=Math.max(end,at+55)}
 for(const c of cards){
  const n=c.n,isEvs=n?.net==='evs',num=isEvs?ovCams(n.netIp).length:c.num,name=n?label(n):t('ovNone'),sub=n?n.netIp||(n.net==='switch'?t(ovKinds.switch):''):t('ovNoneSub');
  const on=c.none?ovSel?.none:n.id&&ovSel?.id===n.id||isEvs&&ovSel?.srv===n.netIp;
  const g=make('g',{class:'ov-card'+(isEvs?' ov-evs':c.none?' ov-none':'')+(on?' on':''),tabindex:0,role:'button','aria-label':[name,sub,num===undefined?'':num+' '+t(c.none?'ovItems':'ovCams')].filter(Boolean).join(' '),'data-ov':c.none?'none':isEvs?'evs:'+n.netIp:n.id});
  const room=c.w-28-(num===undefined?0:62);make('title',{},[name,sub].filter(Boolean).join(' '),g);
  make('rect',{x:c.x,y:c.y,width:c.w,height:60,rx:8},undefined,g);make('text',{x:c.x+14,y:c.y+(sub?25:35),class:'ov-t'},ovFit(name,room+(isEvs?0:12),'600 14px'),g);
  if(sub)make('text',{x:c.x+14,y:c.y+45,class:'ov-s'},ovFit(sub,room+(num===undefined?12:14),'12.5px'),g);
  if(num!==undefined){const e=make('text',{x:c.x+c.w-12,y:c.y+37,class:'ov-n','text-anchor':'end'},String(num),g);make('tspan',{class:'ov-s',dx:3},t(c.none?'ovItems':'ovCams'),e)}
 }
 const cy=(coreTop+coreEnd)/2,g=make('g',{class:'ov-card ov-core'+(ovSel?.core?' on':''),tabindex:0,role:'button','aria-label':label(core),'data-ov':'core'});
 make('rect',{x:CX,y:coreTop,width:CW,height:coreEnd-coreTop,rx:10},undefined,g);make('text',{x:CX+CW/2,y:cy-(core.netModel||core.netIp?5:-5),class:'ov-t','text-anchor':'middle'},ovFit(label(core),CW-16,'600 14px'),g);
 if(core.netModel||core.netIp)make('text',{x:CX+CW/2,y:cy+17,class:'ov-s','text-anchor':'middle'},ovFit(core.netModel||core.netIp,CW-16,'12.5px'),g);
 const focus=document.activeElement?.getAttribute?.('data-ov');
 ovSvg.replaceChildren(out);ovSvg.setAttribute('viewBox',`0 0 1040 ${bottom+30}`);ovSvg.setAttribute('role','group');ovSvg.setAttribute('aria-label',t('ovTab'));
 if(focus)[...ovSvg.querySelectorAll('[data-ov]')].find(e=>e.getAttribute('data-ov')===focus)?.focus();
 const total=evs.reduce((s,n)=>s+ovCams(n.netIp).length,0),legend=el('div');legend.className='ov-legend';
 for(const [k,,c] of Object.values(ovCables)){const s=el('span'),i=el('i');i.style.background=c;s.append(i,t(k));legend.append(s)}
 ovHead.replaceChildren(el('small',uxFill(t('ovCount'),{e:evs.length,c:total})),legend);
}
function ovChoose(key){
 if(uxBusy())return;if($('drawingDialog').open)$('drawingDialog').close(); // 全屏时右侧面板在后面，先退出全屏
 const n=data.find(x=>x.id===key);ovSel=key==='none'?{none:true}:key==='core'?{core:true}:key.startsWith('evs:')?{srv:key.slice(4)}:n?{id:key}:null;ovReset();render();
}
function ovReset(){ovPick.clear();ovOpenIp='';ovAdding=false;ovQuery=''}
ovSvg.addEventListener('click',e=>{const g=e.target.closest('[data-ov]');if(g)ovChoose(g.getAttribute('data-ov'));else if(ovSel)closePanel()});
ovSvg.addEventListener('keydown',e=>{const g=e.target.closest('[data-ov]');if(g&&(e.key==='Enter'||e.key===' ')){e.preventDefault();ovChoose(g.getAttribute('data-ov'))}});

// ---- 切换 ----
function ovShow(on,keep=false){
 if(on===ovOn)return;if(window.mbGuard()||moveSession?.picking)return;
 if(!keep){selected=areaSel=null;multi.clear();mbChanged=new Set();mbSel={area:undefined,up:undefined};$('areaJump').value=''}
 ovOn=on;ovSel=null;ovReset();document.body.classList.toggle('ov-on',on);pnlDel.style.display='';
 try{localStorage.setItem('topology.view',on?'overview':'map')}catch{}
 render();if(!on)updateAreaLabels();
}
// 搜索、数据检查的“定位”都要看区域图
const ovLocatePrev=locate;
window.locate=(id,reveal)=>{if(ovOn&&id)ovShow(false,true);ovLocatePrev(id,reveal)};
const ovClosePrev=window.closePanel;
window.closePanel=()=>{if(!ovOn){ovClosePrev();return}ovSel=null;ovReset();render()};
const ovMenuPrev=togglePnlMenu;
window.togglePnlMenu=()=>{
 if(!ovOn||!pnlMenu.hidden){ovMenuPrev();return}if(uxBusy())return;
 pnlMenu.replaceChildren(pnlBtn('ovAdd',()=>{if(!ovSel?.srv){notifyAction(null,'ovPickEvs');return}ovAdding=true;render();document.querySelector('[data-pk="ov-ip"]')?.focus()},'primary'),pnlBtn('ovAddDev',ovNewDevice));tbOpen(pnlAdd,pnlMenu);
};
const ovDelPrev=pnlDel.onclick;
pnlDel.onclick=e=>{if(ovOn)ovDelete();else ovDelPrev(e)};

// ---- 右侧面板 ----
const ovNode=()=>ovSel?.core?ovCoreNode():ovSel?.srv?ovEvs().find(n=>n.netIp===ovSel.srv):ovSel?.id?data.find(n=>n.id===ovSel.id):null;
const ovPanelPrev=window.renderPanel;
window.renderPanel=(n,detail,map,groups)=>{
 ovTabA.textContent=t('ovTab');ovTabB.textContent=t('ovMapTab');ovTabs.setAttribute('aria-label',t('ovViews'));ovTabA.setAttribute('aria-pressed',ovOn);ovTabB.setAttribute('aria-pressed',!ovOn);ovHelp.textContent=t('ovHint');
 if(!ovOn){ovPanelPrev(n,detail,map,groups);return}
 selected=areaSel=null;multi.clear();ovPanelPrev(undefined,detail,map,groups); // 先走原来的“没有选中”，再填总览图的内容
 if(ovSel&&!ovSel.none&&!ovNode())ovSel=null;
 ovDraw();const node=ovNode(),key=JSON.stringify(ovSel);if(!ovSel){ovLastSel='';return}
 clearTimeout(drawerTimer);document.body.classList.add('panel-open');aside.setAttribute('aria-hidden','false');
 const keep=key===ovLastSel?ovScroll:0;ovLastSel=key;
 pnlDel.style.display=node?.id?'':'none';if(node?.id){pnlDel.disabled=projectWriting||photoBusy;pnlDel.textContent=uxFill(t('ovDevDel'),{name:label(node)})}
 const wrap=el('div');wrap.className='pnl ov-pnl';
 const title=el('div',ovSel.none?t('ovNone'):label(node)+(node.netIp?'　'+node.netIp:''));title.className='pnl-title';
 wrap.append(el('small',uxFill(t('ovSel'),{k:ovSel.none?t('ovNone'):t(ovKinds[node.net])})),title);
 if(ovSel.none||ovSel.srv)ovCamPanel(wrap,ovSel.srv||'');
 if(node){const d=el('details');d.className='ov-info';d.open=node.net!=='evs'||ovInfoOpen;d.ontoggle=()=>{if(node.net==='evs')ovInfoOpen=d.open};d.append(el('summary',t('ovInfo')),ovInfoForm(node));wrap.append(d)}
 detail.replaceChildren(wrap);
 if(!HOST.canEdit)for(const i of wrap.querySelectorAll('input:not(.ov-find),select,textarea'))i.disabled=true;
 aside.scrollTop=ovScroll=keep;
};
let ovInfoOpen=false,ovScroll=0;
aside.addEventListener('scroll',()=>{if(ovOn&&ovSel)ovScroll=aside.scrollTop},{passive:true});
function ovGaps(rows){
 const used=new Set(rows.map(r=>r.chNo).filter(Boolean)),max=Math.max(0,...used),out=[];
 for(let i=1;i<=max;i++)if(!used.has(i)){let j=i;while(j+1<=max&&!used.has(j+1))j++;out.push(j>i?i+'–'+j:String(i));i=j}
 return {max,text:out.slice(0,12).join(lang?', ':'、')+(out.length>12?' …':'')};
}
function ovCamPanel(wrap,srv){
 const rows=ovList(srv).filter(r=>srv||!ovRows().nets.has(r.ip)),gaps=ovGaps(rows),ix=moveIndex(data);
 for(const ip of [...ovPick])if(!rows.some(r=>r.ip===ip))ovPick.delete(ip);
 wrap.append(el('small',srv?uxFill(t('ovSum'),{n:ovCams(srv).length,m:gaps.max||'—'})+(gaps.text?uxFill(t('ovGaps'),{v:gaps.text}):''):t('ovNoneHelp')));
 const tools=el('div'),find=el('input'),bar=el('div'),list=el('div');tools.className='ov-tools';bar.className='ov-bar ov-edit';list.className='ov-list';
 find.type='search';find.className='ov-find';find.placeholder=t('ovFind');find.setAttribute('aria-label',t('ovFind'));find.value=ovQuery;find.dataset.pk='ov-find';
 if(srv)tools.append(pnlBtn('ovAdd',()=>{ovAdding=!ovAdding;render();document.querySelector('[data-pk="ov-ip"]')?.focus()},'primary ov-edit'));
 tools.append(find);wrap.append(tools);if(srv&&ovAdding&&HOST.canEdit)wrap.append(ovAddForm(srv));wrap.append(bar,list);
 const sync=()=>{
  const pool=rows.filter(r=>ovPick.has(r.ip)&&r.pool);bar.hidden=!ovPick.size;
  bar.replaceChildren(el('b',uxFill(t('ovPicked'),{n:ovPick.size})),pnlBtn('ovMove',()=>ovMoveOpen(srv,rows.filter(r=>ovPick.has(r.ip)))),...(pool.length?[pnlBtn('',()=>camPoolOpen(pool.flatMap(r=>r.nodes.map(n=>n.id))),'',t('ovPlace')+(pool.length<ovPick.size?' ('+pool.length+')':''))]:[]),pnlBtn('ovClear',()=>{ovPick.clear();draw()}));
 };
 function draw(){
  const q=fzTokens(ovQuery),shown=[];
  for(const r of rows){
   const n=r.nodes[0],area=ix.area(n.id),where=ovRows().nets.has(r.ip)?t('ovNotCam'):r.pool?t('ovNoArea'):area?.area?areaTitle(area.area,area.areaEn,area.areaSr):t('ovNoBox');
   if(q.length&&!fzMatch([r.ip,r.name,r.chNo||'',where,ckCodes(r.nodes)].join(' | '),q))continue;
   const row=el('div'),c=el('input'),b=button('',()=>{ovOpenIp=ovOpenIp===r.ip?'':r.ip;render()}),main=el('span'),tag=el('em',r.nodes.length>1?t('ovDup'):r.held?t('heldTag'):where),isOpen=ovOpenIp===r.ip,k=ckWorst(r);
   row.className='ov-row'+(isOpen?' on':'')+(k?' ck-'+k:'');row.dataset.ip=r.ip;if(k)row.title=r.tags.map(x=>x.note).filter(Boolean).join('；');
   c.type='checkbox';c.className='ov-edit';c.setAttribute('aria-label',r.ip);c.checked=ovPick.has(r.ip);c.disabled=!!r.held;if(r.held)c.title=t('ovHeld');c.onchange=()=>{c.checked?ovPick.add(r.ip):ovPick.delete(r.ip);sync()};
   b.className='ov-line-btn';b.setAttribute('aria-expanded',isOpen);main.append(el('i',r.ip),el('span',r.name||'（'+t('xlNoName')+'）'));if(r.pool||r.held||r.nodes.length>1)tag.className='warn';
   b.append(el('b',r.chNo||'—'),main,tag);row.append(c,b);if(isOpen)row.append(ovCamEdit(r));shown.push(row);
  }
  list.replaceChildren(...(shown.length?shown:[el('p',t('ovEmpty'))]));sync();
 }
 find.oninput=()=>{ovQuery=find.value;draw();if(!HOST.canEdit)for(const i of list.querySelectorAll('input,select'))i.disabled=true};draw();
}
// 点开一行：名称、IP 和原来的摄像头信息框（服务器、通道号、类型、型号）
function ovCamEdit(r){
 const n=r.nodes[0],box=el('div'),info=camDetail(n),acts=el('div');box.className='ov-cam';acts.className='ux-row';
 [...info.querySelectorAll(':scope>.cam-line')].slice(0,2).forEach(x=>x.remove()); // IP 和名称下面有能改的
 const later=fn=>setTimeout(fn,0),ids=new Set(r.nodes.map(x=>x.id));
 const ip=pnlInput(r.ip,'',(v,i)=>{
  if(v===r.ip)return;const no=!ipOK(v)?'ipInvalid':ovRows().nets.has(v)?'ovNet':'';const has=data.find(x=>x.ip===v);
  if(no||has){i.value=r.ip;notifyAction(false,no||'saveFailed',no?'':v+' · '+label(has));return}
  later(()=>{ovOpenIp=v;if(!camCommit(data.map(x=>ids.has(x.id)?{...x,ip:v}:x),'ipChanged',v))ovOpenIp=r.ip})},'ov-cip:'+r.ip);
 const name=pnlInput(camNamed(n)?label(n):'',t('inlineNamePh'),v=>{if(v&&v!==label(n))later(()=>pnlPatch(n.id,{name:v},'renamed',v))},'ov-cname:'+r.ip);
 info.prepend(camLine('IP',ip),camLine(t('name'),name));
 acts.append(r.pool?pnlBtn('ovPlace',()=>camPoolOpen(r.nodes.map(x=>x.id)),'primary ov-edit'):pnlBtn('ovGo',()=>camGo(n.id),'primary'),pnlBtn('ovDel',()=>ovCamDelete(r),'danger ov-edit'));
 box.append(info,acts);return box;
}
function ovCamDelete(r){
 if(uxBusy())return;const ids=new Map(r.nodes.map(n=>[n.id,n]));
 if(data.some(n=>ids.has(n.parent))){notifyAction(false,'ovHasKids');return}
 if(!window.confirm(uxFill(t('ovDelAsk'),{ip:r.ip,name:r.name||'—'}))){notifyAction(null,'cancelled');return}
 const past=id=>{while(ids.has(id))id=ids.get(id).below??null;return id};
 camCommit(data.filter(n=>!ids.has(n.id)).map(n=>ids.has(n.below)?{...n,below:past(n.below)}:n),'ovDeleted',r.ip);
}
function ovAddForm(srv){
 const box=el('div'),ip=el('input'),name=el('input'),form=camForm(()=>ip.value.trim()),dev=pickList(mbDeviceItems(new Set()).filter(i=>i.value),t('mbSearchDev'));box.className='ov-add ov-edit';
 ip.placeholder=t('inlineIpPh');name.placeholder=t('inlineNamePh');ip.autocomplete=name.autocomplete='off';ip.dataset.pk='ov-ip';
 const seed=(p={})=>{const v=form.value();form.prefill({srv,chNo:p.chNo,camType:p.camType||v.camType,camModel:p.camModel||v.camModel})};seed();
 form.box.querySelector('.cam-line').hidden=true; // 服务器就是这台 EVS
 const go=()=>{
  const v=ip.value.trim();if(!ipOK(v)){notifyAction(false,'ipInvalid');ip.focus();return}
  if(ovRows().nets.has(v)){notifyAction(false,'ovNet');ip.focus();return}
  if(!form.check()){notifyAction(false,'saveFailed',form.box.querySelector('.cam-warn').textContent);form.ch.focus();return}
  const same=data.filter(n=>n.ip===v),owner=same.map(n=>n.srv||n.xlHold?.srv).find(Boolean),extra=form.value();
  if(owner){notifyAction(false,'saveFailed',uxFill(t('ovTaken'),{s:ovEvsName(owner)}));ip.focus();return}
  let next;
  if(same.length)next=data.map(n=>{if(n.ip!==v)return n;const m={...n,srv:extra.srv};if(extra.chNo)m.chNo=extra.chNo;for(const k of ['camType','camModel'])if(!m[k]&&extra[k])m[k]=extra[k];if(name.value.trim()&&!camNamed(m))m.name=name.value.trim();return m});
  else next=data.concat({id:crypto.randomUUID(),...(dev.value?{parent:dev.value}:{parent:null,pool:true}),ip:v,name:name.value.trim()||v,en:'',sr:'',...extra});
  form.done();if(camCommit(next,same.length?'ovLinked':'ovAdded',v+(name.value.trim()?' · '+name.value.trim():'')))document.querySelector('[data-pk="ov-ip"]')?.focus(); // 接着加下一个
 };
 for(const i of [ip,name,form.ch])i.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();if(i===ip&&!name.value.trim())name.focus();else go()}if(e.key==='Escape'){e.preventDefault();ovAdding=false;render()}};
 ip.onchange=()=>form.refresh();
 const acts=el('div');acts.className='ux-row';acts.append(pnlBtn('ovSave',go,'primary'),pnlBtn('cancel',()=>{ovAdding=false;render()}));
 box.append(el('b',uxFill(t('ovNewTitle'),{s:ovEvsName(srv)})),camLine('IP',ip),camLine(t('name'),name),form.box,camLine(t('ovDev'),dev),el('small',t('ovDevHelp')),acts);return box;
}
// 批量改到另一台 EVS：先列出每个摄像头的新通道号，确认后一次保存，可以撤回
function ovMoveOpen(from,rows){
 if(uxBusy()||!rows.length)return;const targets=ovEvs().filter(n=>n.netIp!==from);if(!targets.length){notifyAction(false,'ovNoTarget');return}
 const sel=el('select'),table=el('table'),wrap=el('div'),warn=el('small'),foot=el('footer');wrap.className='ck-wrap';table.className='ck-table';warn.className='cam-warn';let inputs=[];
 sel.append(new Option(t('camPick'),''),...targets.map(n=>new Option(ovEvsName(n.netIp),n.netIp)));
 const check=()=>{
  const used=camUsed(sel.value,''),seen=new Map();let bad='';
  for(const [r,i] of inputs){const v=camParseCh(i.value);let e='';if(!v)e=t('camBadCh');else if(used.has(v))e=uxFill(t('camTaken'),{srv:sel.value,ch:v,who:used.get(v)});else if(seen.has(v))e=uxFill(t('camTaken'),{srv:sel.value,ch:v,who:seen.get(v)});if(v)seen.set(v,r.ip);i.classList.toggle('bad',!!e);bad||=e}
  warn.textContent=bad;go.disabled=!sel.value||!!bad;
 };
 const draw=()=>{
  const used=new Set(camUsed(sel.value,'').keys()),tb=el('tbody'),head=el('tr'),th=el('thead');inputs=[];for(const k of ['ip','name','ovOldCh','ovNewCh'])head.append(el('th',t(k)));th.append(head);
  const keep=new Set(sel.value?rows.filter(r=>r.chNo&&!used.has(r.chNo)).map(r=>r.chNo):[]);let next=Math.max(0,...used,...keep)+1;
  for(const r of rows){const tr=el('tr'),i=el('input'),td=el('td');i.inputMode='numeric';i.oninput=check;i.setAttribute('aria-label',r.ip+' '+t('ovNewCh'));if(sel.value)i.value=keep.delete(r.chNo)?r.chNo:next++;else i.disabled=true;
   if(sel.value&&r.chNo&&Number(i.value)!==r.chNo)tr.className='ck-miss';td.append(i);tr.append(el('td',r.ip),el('td',r.name||'—'),el('td',r.chNo||'—'),td);tb.append(tr);inputs.push([r,i])}
  table.replaceChildren(th,tb);check();
 };
 const go=button(t('ovMoveGo'),()=>{
  const at=new Map(inputs.map(([r,i])=>[r.ip,camParseCh(i.value)])),srv=sel.value;camDlg.close();
  if(camCommit(data.map(n=>at.has(n.ip)?{...n,srv,chNo:at.get(n.ip)}:n),'camSaved',uxFill(t('ovMoved'),{s:ovEvsName(srv)})+' · '+at.size)){ovPick.clear();render()}
 },'primary');
 sel.onchange=draw;wrap.append(table);foot.append(go,button(t('cancel'),()=>camDlg.close()));camDlg.className='wide';
 camDlg.replaceChildren(el('h2',t('ovMoveTitle')),el('p',t('ovMoveHelp')),camLine(t('ovTarget'),sel),wrap,warn,foot);draw();camDlg.showModal();
}

// ---- 总览图上的设备：名称、IP、接线 ----
function ovCreate(node){return {id:crypto.randomUUID(),parent:null,areaSlot:true,ip:'',name:node.name,en:node.en||'',sr:node.sr||'',net:node.net,netIp:node.netIp||''}}
function ovSet(node,fields,also=x=>x){
 let base=node.id?data:data.concat(node=ovCreate(node));
 const clean=n=>{const m={...n,...fields};for(const k of Object.keys(fields))if(!['name','en','sr'].includes(k)&&!m[k])delete m[k];return m};
 return camCommit(base.map(n=>also(n.id===node.id?clean(n):n)),'ovSaved',label({...node,...fields}));
}
function ovIpFree(v,self){if(v&&!ipOK(v))return 'ipInvalid';return v&&ovEvs().concat(ovNets()).some(n=>n.netIp===v&&n!==self&&(!n.id||n.id!==self?.id))?'ovIpUsed':''}
function ovFields(node,change){
 const later=fn=>setTimeout(fn,0),box=el('div'),key=k=>'ov-'+k+':'+(node.id||node.netIp||node.net),pick=(k,items,cur,fn=v=>change({[k]:v}))=>{const s=el('select');s.dataset.pk=key(k);s.append(...items.map(([v,x])=>new Option(x,v)));s.value=cur||'';s.onchange=()=>later(()=>fn(s.value,s));return s};
 box.className='cam-box ov-form';const nf=nameField(node),text=(k,ph='')=>pnlInput(node[k]||'',ph,v=>later(()=>change({[k]:v})),key(k));
 box.append(camLine(t('ovName'),pnlInput(node[nf]||(node.name?label(node):''),'',(v,i)=>{if(!v){i.value=label(node);return}later(()=>change({[nf]:v,...(!node.name?{name:v}:{})}))},key('name'))));
 box.append(camLine(t('ovIp'),pnlInput(node.netIp||'','',(v,i)=>{
  const no=v===(node.netIp||'')?'same':ovIpFree(v,node)||(node.net==='evs'&&!v?'ovNeedIp':'');if(no){i.value=node.netIp||'';if(no!=='same')notifyAction(false,no);return}later(()=>change({netIp:v}))},key('ip'))));
 if(node.net==='core')box.append(camLine(t('camModel'),text('netModel')));
 else{
  if(node.net!=='evs')box.append(camLine(t('ovKind'),pick('net',Object.entries(ovKinds).filter(([k])=>k!=='core'&&k!=='evs').map(([k,x])=>[k,t(x)]),node.net,v=>change({net:v,...(v==='switch'?{netTo:'',netZone:'',netZoneEn:'',netZoneSr:''}:{})}))));
  if(node.net!=='evs'&&node.net!=='switch')box.append(camLine(t('ovTo'),pick('netTo',[['',label(ovCoreNode())],...ovNets().filter(n=>n.net==='switch'&&n.id!==node.id).map(n=>[n.id,label(n)+(n.netIp?' '+n.netIp:'')])],data.some(n=>n.id===node.netTo)?node.netTo:'')));
  box.append(camLine(t('ovPort'),text('netPort','GE 5/0/6')),camLine(t('ovPort2'),text('netPort2')),camLine(t('ovCable'),pick('netCable',[['',t('ovUnset')],...Object.entries(ovCables).map(([k,x])=>[k,t(x[0])])],node.netCable)));
 }
 // 位置：核心交换机所在的地方是默认；接在交换机下面的设备跟着交换机走
 if(node.net!=='switch'&&!node.netTo){
  const zones=[...new Set(ovNets().map(n=>n.netZone).filter(Boolean))],home=ovCoreNode().netZone||'',isCore=node.net==='core';
  const put=v=>{const z=data.find(n=>n.netZone===v);change({netZone:v,netZoneEn:z?.netZoneEn||'',netZoneSr:z?.netZoneSr||''})};
  if(isCore)box.append(camLine(t('ovZone'),pnlInput(ovZoneTitle(home),'',v=>later(()=>change({[['netZone','netZoneEn','netZoneSr'][home?lang:0]]:v})),key('zone'))));
  else box.append(camLine(t('ovZone'),pick('netZone',[...(home?[]:[['','—']]),...zones.map(z=>[z,ovZoneTitle(z)]),['+',t('ovZoneNew')]],node.netZone||home,(v,s)=>{if(v==='+'){v=(prompt(t('ovZoneAsk'))||'').trim();if(!v){s.value=node.netZone||home;return}}put(v)})));
 }
 return box;
}
function ovInfoForm(node){
 return ovFields(node,fields=>{
  const old=node.netIp;
  if(node.net==='evs'&&'netIp' in fields){ // 改 EVS 地址：摄像头里记的服务器地址一起改
   const n=ovList(old).length;if(n&&!window.confirm(uxFill(t('ovIpAsk'),{a:old,b:fields.netIp,n}))){render();return}
   const was=ovSel;ovSel={srv:fields.netIp};if(!ovSet(node,fields,x=>{const m=x.srv===old?{...x,srv:fields.netIp}:x;return m.xlHold?.srv===old?{...m,xlHold:{...m.xlHold,srv:fields.netIp}}:m})){ovSel=was;render()}return;
  }
  if(node.net==='switch'&&fields.net&&data.some(n=>n.netTo===node.id)){notifyAction(false,'ovDevKids');render();return}
  if(node.net==='core'&&'netZone' in fields&&node.netZone){ // 位置改名：同一位置的设备一起改
   const from=node.netZone;ovSet(node,fields,x=>x.net&&x.netZone===from&&x.id!==node.id?{...x,netZone:fields.netZone}:x);return}
  ovSet(node,fields);
 });
}
function ovNewDevice(){
 if(uxBusy())return;let node={net:'evs',name:'',en:'',sr:'',netIp:''};const body=el('div'),foot=el('footer');
 const draw=()=>{const kind=el('select');kind.append(...Object.entries(ovKinds).filter(([k])=>k!=='core').map(([k,x])=>new Option(t(x),k)));kind.value=node.net;kind.onchange=()=>{node={...node,net:kind.value,netTo:'',netZone:''};draw()};
  const form=ovFields(node,f=>{node={...node,...f};draw()});if(node.net!=='evs')form.children[2].remove();body.replaceChildren(camLine(t('ovKind'),kind),form)};
 foot.append(button(t('ovSave'),()=>setTimeout(()=>{ // 等最后一格先写进来
  const no=!node.name?'ovNeedName':node.net==='evs'&&!node.netIp?'ovNeedIp':ovIpFree(node.netIp,null);if(no){notifyAction(false,no);return}
  const n={...ovCreate(node)};for(const k of ['netTo','netPort','netPort2','netCable','netZone','netZoneEn','netZoneSr'])if(node[k])n[k]=node[k];
  camDlg.close();ovReset();ovSel=n.net==='evs'?{srv:n.netIp}:{id:n.id};if(!camCommit(data.concat(n),'ovSaved',label(n))){ovSel=null;render()}
 },20),'primary'),button(t('cancel'),()=>camDlg.close()));
 camDlg.className='';camDlg.replaceChildren(el('h2',t('ovNewDev')),body,foot);draw();camDlg.showModal();
}
function ovDelete(){
 const node=ovNode();if(!node?.id||uxBusy())return;
 if(node.net==='evs'&&ovList(node.netIp).length){notifyAction(false,'saveFailed',uxFill(t('ovDevFull'),{n:ovList(node.netIp).length}));return}
 if(data.some(n=>n.netTo===node.id)){notifyAction(false,'ovDevKids');return}
 if(!window.confirm(uxFill(t('ovDevDelAsk'),{name:label(node)}))){notifyAction(null,'cancelled');return}
 ovSel=null;camCommit(data.filter(n=>n.id!==node.id),'ovDeleted',label(node));
}
// 打开时先看总览图；之后记住上次看的是哪张
let ovFirst='overview';try{ovFirst=localStorage.getItem('topology.view')||ovFirst}catch{}
if(data.length&&ovFirst==='overview')ovShow(true);else render();
