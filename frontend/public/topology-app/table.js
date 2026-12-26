'use strict';
/* ===== UI helpers + editable sheet views ===== */
function toast(msg, err) {
  const t = document.createElement('div'); t.className = 'toast' + (err ? ' err' : ''); t.textContent = msg;
  $('#toasts').append(t); setTimeout(() => t.remove(), err ? 6000 : 2800);
}
let modalClose = null;
function openModal({ title, body, buttons, onOpen, wide }) {
  const m = $('#modal'); $('#mTitle').textContent = title;
  const b = $('#mBody'); b.innerHTML = ''; if (typeof body === 'string') b.innerHTML = body; else b.append(body);
  $('.box', m).style.width = wide ? 'min(860px,100%)' : '';
  const f = $('#mFoot'); f.innerHTML = '';
  const close = () => { m.classList.remove('show'); modalClose = null; };
  (buttons || [{ label: '关闭' }]).forEach(bt => {
    const el = document.createElement('button'); el.className = 'btn' + (bt.primary ? ' primary' : '') + (bt.danger ? ' danger' : '');
    el.textContent = bt.label;
    el.onclick = async () => { if (bt.onClick) { const r = await bt.onClick(); if (r === false) return; } close(); };
    f.append(el);
  });
  m.classList.add('show'); modalClose = close;
  if (onOpen) onOpen(b);
  const first = b.querySelector('input,select,textarea'); if (first) setTimeout(() => first.focus(), 30);
}
function confirmBox(title, html, okLabel = '确定', danger) {
  return new Promise(res => openModal({ title, body: html, buttons: [{ label: '取消', onClick: () => res(false) }, { label: okLabel, primary: !danger, danger, onClick: () => res(true) }] }));
}
function popMenu(x, y, items) {
  $$('.popmenu').forEach(p => p.remove());
  const m = document.createElement('div'); m.className = 'popmenu';
  for (const it of items) {
    if (!it) continue;
    const b = document.createElement('button'); b.textContent = it.label; if (it.danger) b.className = 'danger';
    b.onclick = () => { m.remove(); it.fn(); }; m.append(b);
  }
  document.body.append(m);
  const r = m.getBoundingClientRect();
  m.style.left = Math.min(x, innerWidth - r.width - 8) + 'px'; m.style.top = Math.min(y, innerHeight - r.height - 8) + 'px';
  setTimeout(() => document.addEventListener('pointerdown', function h(e) { if (!m.contains(e.target)) { m.remove(); document.removeEventListener('pointerdown', h); } }), 0);
}
function datalist(id, values, labels) {
  let dl = document.getElementById(id);
  if (!dl) { dl = document.createElement('datalist'); dl.id = id; document.body.append(dl); }
  dl.innerHTML = values.map((v, i) => `<option value="${esc(v)}"${labels && labels[i] != null && str(labels[i]) !== str(v) ? ` label="${esc(labels[i])}"` : ''}></option>`).join('');
  return id;
}

/* ---------- table selection and bulk actions ---------- */
const selectedDeviceIds = new Set();
const BULK_DELETE_SHEETS = {
  devices:{stem:'device',action:'删除选中的设备',name:'设备',
    fields:['设备名','区域','柜号','类型'],
    hint:'所选设备将从设备清单移除。连接表保留，引用缺失设备的连线会标记对应端设备不在清单。'},
  links:{stem:'link',action:'删除选中的连线',name:'连线记录',
    fields:['线缆编号','A端设备','A端端口','B端设备','B端端口','状态'],
    hint:'由设备端口配置定义的端口在断开后会显示为空闲。'},
  checks:{stem:'check',action:'删除选中的待核对记录',name:'待核对记录',
    fields:['序号','区域','类别','位置','现在的记录 / 问题','线缆编号'],
    hint:'这次只删除所选的核对事项。'},
  routes:{stem:'route',action:'删除选中的光缆去向',name:'光缆去向',
    fields:['层级','起点','终点'],
    hint:'如有对应的连接表记录，出图仍会使用该连线。'},
  ips:{stem:'ip',action:'删除选中的 IP',name:'IP 地址',
    fields:['IP 地址','对应设备','用途 / 名称','状态'],
    hint:'只删除 IP 地址表里的记录，设备和连线不变。'},
};
const ROW_SELECTION = Object.fromEntries(Object.entries(BULK_DELETE_SHEETS).map(([sheet,c])=>{
  const actions=[{id:c.stem+'-batch-delete',label:c.action,run:()=>confirmBulkDeleteRows(sheet),style:'danger'}];
  if(sheet==='devices')actions.unshift({id:'device-batch-open',label:'批量应用模板',run:openBatchDeviceTemplates,style:'primary'});
  return [sheet,{...c,ids:sheet==='devices'?selectedDeviceIds:new Set(),actions}];
}));

function sheetSelectionBar(sheet) {
  const c=ROW_SELECTION[sheet];
  if(!c)return '';
  return `<div class="device-batch-bar">
    <span id="${c.stem}-selection-count" role="status" data-raw="1"></span>
    ${c.actions.map(action=>`<button class="btn sm ${action.style}" id="${action.id}" type="button">${esc(T(action.label))}</button>`).join('')}
    <button class="btn sm" id="${c.stem}-selection-clear" type="button">${esc(T(sheet==='devices'?'取消设备选择':'取消选择'))}</button>
  </div>`;
}

function selectionHead(sheet) {
  const c=ROW_SELECTION[sheet], label=T('选择当前筛选结果');
  return `<th class="device-batch-cell"><input type="checkbox" id="${c.stem}-select-filtered" aria-label="${esc(label)}" title="${esc(label)}"></th>`;
}

function selectionCell(sheet,row) {
  const value=col=>disp(sheet,col,row[col]);
  let label;
  if(sheet==='devices')label=T('选择设备')+' '+value('设备名');
  else if(sheet==='links')label=T('选择连线')+' '+[value('线缆编号'),value('A端设备')+' → '+value('B端设备')].filter(Boolean).join(' · ');
  else if(sheet==='checks')label=T('选择待核对记录')+' '+[value('序号'),value('区域'),value('位置')].filter(Boolean).join(' · ');
  else if(sheet==='ips')label=T('选择 IP')+' '+value('IP 地址');
  else label=T('选择光缆去向')+' '+value('起点')+' → '+value('终点');
  return `<td class="device-batch-cell"><input type="checkbox" data-batch-id="${esc(row._id)}" aria-label="${esc(label)}"></td>`;
}

function syncSheetSelection(sheet,visible=filteredRows(sheet)) {
  const grid=$('#g-'+sheet);
  if(!grid)return;
  const c=ROW_SELECTION[sheet],live=new Set(rows(sheet).map(r=>r._id));
  for(const id of c.ids)if(!live.has(id))c.ids.delete(id);
  let shown=0;
  for(const cb of $$('[data-batch-id]',grid)){
    cb.checked=c.ids.has(cb.dataset.batchId);
    cb.disabled=!!S.readOnlyHard;
    if(cb.checked)shown++;
  }
  const hidden=c.ids.size-shown,head=$('#'+c.stem+'-select-filtered',grid);
  head.checked=shown>0&&shown===visible.length;
  head.indeterminate=shown>0&&shown<visible.length;
  head.disabled=!visible.length||!!S.readOnlyHard;
  const count=LANG!=='zh' ? L3('',`${c.ids.size} selected${hidden?` · ${hidden} outside the filter`:''}`,`izabrano: ${c.ids.size}${hidden?` · van filtera: ${hidden}`:''}`)
    : `已选 ${c.ids.size} ${sheet==='devices'?'台':'条'}${hidden?` · ${hidden} ${sheet==='devices'?'台':'条'}未显示在当前筛选结果中`:''}`;
  $('#'+c.stem+'-selection-count').textContent=count;
  for(const action of c.actions)$('#'+action.id).disabled=!c.ids.size||!!S.readOnlyHard;
  $('#'+c.stem+'-selection-clear').disabled=!c.ids.size;
}

function bindSheetSelection(sheet,grid) {
  const c=ROW_SELECTION[sheet];
  grid.addEventListener('change',e=>{
    const box=e.target;
    if(box.id===c.stem+'-select-filtered'){
      for(const row of filteredRows(sheet)){
        if(box.checked)c.ids.add(row._id); else c.ids.delete(row._id);
      }
    } else if(box.dataset.batchId!==undefined){
      if(box.checked)c.ids.add(box.dataset.batchId);else c.ids.delete(box.dataset.batchId);
    } else return;
    syncSheetSelection(sheet);
  });
  $('#'+c.stem+'-selection-clear').onclick=()=>{
    c.ids.clear();
    syncSheetSelection(sheet);
  };
  for(const action of c.actions)$('#'+action.id).onclick=action.run;
}

// Store original indexes and delete in reverse order, so undo restores the exact row order.
function bulkDeleteOps(sheet,selection) {
  return rows(sheet).map((row,index)=>({t:'del',sheet,row,index}))
    .filter(op=>selection.has(op.row._id)).reverse();
}

function confirmBulkDeleteRows(sheet) {
  if(S.readOnlyHard)return;
  finishEdit(true);
  const c=ROW_SELECTION[sheet];
  const selection=new Set(c.ids);
  const toDelete=bulkDeleteOps(sheet,selection).reverse();
  if(!toDelete.length)return;
  // Compare the reviewed row snapshot again before any deletion is committed.
  const reviewed=new Map(toDelete.map(({row})=>[row._id,JSON.stringify(row)]));
  const count=LANG!=='zh'?L3('',`Delete ${toDelete.length} selected ${T(c.name).toLowerCase()}?`,`Obrisati izabrano (${toDelete.length}, ${T(c.name).toLowerCase()})?`):`删除已选的 ${toDelete.length} ${sheet==='devices'?'台':'条'}${c.name}？`;
  const body=`<p data-raw="1">${esc(count)}</p>
    <p class="hint">${esc(T(c.hint))} ${esc(T('删除后可用一次撤销恢复。'))}</p>
    <div class="batch-template-preview batch-delete-preview"><table class="dict-t"><thead><tr>
      ${['行号',...c.fields].map(col=>`<th>${esc(T(col))}</th>`).join('')}
    </tr></thead><tbody>${toDelete.map(({row,index})=>`<tr><td>${index+2}</td>
      ${c.fields.map(col=>`<td data-raw="1">${esc(disp(sheet,col,row[col]))}</td>`).join('')}
      </tr>`).join('')}</tbody></table></div>`;
  openModal({title:c.action,body,wide:true,buttons:[{label:'取消'},{label:'删除',danger:true,onClick:()=>{
    const ops=bulkDeleteOps(sheet,selection);
    if(ops.length!==reviewed.size||ops.some(p=>reviewed.get(p.row._id)!==JSON.stringify(p.row))){
      toast(T('记录已变更，请重新选择'),true);
      return false;
    }
    for(const op of ops)c.ids.delete(op.row._id);
    // This commit removes selected rows from one table and creates one undo step.
    commit(ops,c.action);
  }}]});
}

function planDeviceTemplateBatch(ids, chosen, mappings) {
  return ids.map(id=>{
    const row=rowById('devices',id);
    if(!row) return {status:'blocked',issue:T('设备记录已变更'),ops:[]};
    const type=row['类型'];
    const template=chosen.get(type);
    if(!template || !S.state.templates.includes(template) || template['类型']!==type) {
      return {row,status:'waiting',issue:T('请选择这一类型的模板'),ops:[]};
    }
    const userPorts=mappings.get(id)||new Map();
    const plan=templatePortPlan(row,type,template['端口配置'],userPorts);
    const issue=templatePlanIssue(plan,userPorts);
    if(plan.missing.length||plan.collisions.length) return {row,status:'blocked',issue,ops:[],choices:plan.choices,userPorts};
    if(issue) return {row,status:'confirm',issue,ops:[],choices:plan.choices,userPorts};
    const ops=[...setCellOps('devices',row,'端口配置',template['端口配置']),...plan.ops];
    return {row,status:ops.length?'ready':'same',ops,endpointCount:plan.ops.length,choices:plan.choices,userPorts,template};
  });
}

function applyDeviceTemplateBatch(items) {
  const byCell=new Map();
  for(const item of items.filter(d=>d.status==='ready')) for(const op of item.ops) {
    const key=JSON.stringify([op.sheet,op.id,op.col]);
    if(byCell.has(key)&&byCell.get(key).val!==op.val)return false;
    byCell.set(key,op);
  }
  if(!byCell.size)return false;
  for(const item of items) if(item.status==='ready'||item.status==='same') selectedDeviceIds.delete(item.row._id);
  commit([...byCell.values()],'批量应用模板');
  return true;
}

function openBatchDeviceTemplates() {
  if(S.readOnlyHard)return;
  finishEdit(true);
  const ids=rows('devices').filter(d=>selectedDeviceIds.has(d._id)).map(d=>d._id);
  if(!ids.length)return;
  const types=[...new Set(ids.map(id=>rowById('devices',id)['类型']))];
  const catalog=S.state.templates.slice();
  const chosen=new Map(), mappings=new Map();
  const wrap=document.createElement('div');
  wrap.className='batch-template-dialog';
  wrap.innerHTML=`<div class="batch-template-groups">${types.map((type,i)=>{
    const available=catalog.filter(t=>t['类型']===type);
    return `<label for="batch-template-${i}"><span data-raw="1">${esc(disp('devices','类型',type)||T('类型未填写'))}</span>
      <select id="batch-template-${i}" data-template-group="${i}" data-raw="1"${available.length?'':' disabled'}>
        <option value="">${esc(T(available.length?'选择模板':'这一类型暂无模板'))}</option>
        ${available.map(t=>`<option value="${catalog.indexOf(t)}">${esc(templateLabel(t))}</option>`).join('')}
      </select></label>`;
  }).join('')}</div><div id="batch-template-count" class="hint" role="status" data-raw="1"></div>
  <div id="batch-template-preview" class="batch-template-preview"></div>`;
  const counts=items=>items.reduce((c,p)=>(c[p.status]++,c),{ready:0,same:0,waiting:0,confirm:0,blocked:0});
  const preview=$('#batch-template-preview',wrap);
  const messages={ready:'可以应用',same:'已是该模板',waiting:'待选模板',confirm:'需要确认',blocked:'有冲突'};
  function render() {
    const result=planDeviceTemplateBatch(ids,chosen,mappings);
    const c=counts(result);
    const updates=result.reduce((sum,p)=>sum+(p.endpointCount||0),0);
    $('#batch-template-count',wrap).textContent=[...Object.entries(c).filter(([,n])=>n).map(([k,n])=>`${T(messages[k])} ${n}`),`${T('将同步更新连线端点')} ${updates}`].join(' · ');
    const top=preview.scrollTop;
    preview.innerHTML=`<table class="dict-t"><thead><tr><th>${esc(T('设备'))}</th><th>${esc(T('模板匹配状态'))}</th><th>${esc(T('端口配置'))}</th></tr></thead><tbody>${result.map((item,i)=>{
      const details = item.issue ? `<div class="hint">${esc(item.issue)}</div>`
        : item.template ? `<div class="hint">${esc(item.template['端口配置'])}</div>` : '';
      const mapping = (item.choices||[]).map(({atom,candidates,stack,selected},j)=>{
        const input=`batch-port-${i}-${j}`;
        if(stack){
          const L=stackSplitLabels(stack);
          return `<label class="template-map-row" for="${input}"><span>${esc(L.label)}</span><select id="${input}" data-map-device="${esc(item.row._id)}" data-map-port="${esc(atom)}" data-raw="1">
            ${namedOptions(candidates,selected,v=>L[v])}</select></label>`;
        }
        return `<label class="template-map-row" for="${input}"><span>${esc(nmEn(atom))}</span><select id="${input}" data-map-device="${esc(item.row._id)}" data-map-port="${esc(atom)}" data-raw="1">
          <option value="">${esc(T('选择对应端口'))}</option>${namedOptions(candidates,item.userPorts.get(atom),nmEn)}</select></label>`;
      }).join('');
      return `<tr><td data-raw="1">${esc(item.row ? disp('devices','设备名',item.row['设备名']) : T('设备记录已变更'))}</td>
        <td data-raw="1">${esc(T(messages[item.status]))}</td><td data-raw="1">${details}${mapping}</td></tr>`;
    }).join('')}</tbody></table>`;
    preview.scrollTop=top;
    const apply=$('#mFoot .primary');
    if(apply){
      apply.disabled=!c.ready;
      apply.textContent=c.ready ? (c.waiting||c.confirm||c.blocked
        ? L3(`仅应用可用的 ${c.ready} 台`,`Apply to ${c.ready} eligible devices only`,`Primeni samo na ispravne (${c.ready})`)
        : L3(`应用 ${c.ready} 台`,`Apply to ${c.ready} devices`,`Primeni na uređaje: ${c.ready}`)) : T('批量应用模板');
    }
  }
  wrap.addEventListener('change',e=>{
    const el=e.target;
    if(el.dataset.templateGroup!==undefined){
      const type=types[+el.dataset.templateGroup];
      if(el.value==='')chosen.delete(type); else chosen.set(type,catalog[+el.value]);
      for(const id of ids) if(rowById('devices',id)?.['类型']===type)mappings.delete(id);
    } else if(el.dataset.mapDevice!==undefined) {
      const id=el.dataset.mapDevice;
      if(!mappings.has(id))mappings.set(id,new Map());
      mappings.get(id).set(el.dataset.mapPort,el.value);
    } else return;
    const focus=el.id;
    render();
    if(focus)$('#'+focus,wrap)?.focus();
  });
  openModal({title:'批量应用模板',body:wrap,wide:true,onOpen:render,buttons:[
    {label:'取消'},
    {label:'批量应用模板',primary:true,onClick:()=>{
      const items=planDeviceTemplateBatch(ids,chosen,mappings);
      const ready=items.filter(x=>x.status==='ready');
      if(!ready.length || !applyDeviceTemplateBatch(items)) {
        toast(T('没有可以应用的设备或连线端口有冲突'),true);
        render();
        return false;
      }
      toast(L3(`已更新 ${ready.length} 台设备`,`Updated ${ready.length} devices`,`Ažurirano uređaja: ${ready.length}`));
    }},
  ]});
}

/* ---------- sheet view ---------- */
const UI = { devices: { q: '', f: {}, sort: null }, links: { q: '', f: {}, sort: null }, checks: { q: '', f: {}, sort: null }, routes: { q: '', f: {}, sort: null }, ips: { q: '', f: {}, sort: null } };
const FILTERS = {
  devices: [
    { key: '区域', label: '区域', opts: () => S.idx.areas },
    { key: '类型', label: '类型', opts: () => S.state.options['设备类型'] || [] },
    { key: '柜号', label: '柜号', opts: () => [...new Set(rows('devices').filter(d => !UI.devices.f['区域'] || d['区域'] === UI.devices.f['区域']).map(d => str(d['柜号']) || '（无柜号/终端）'))].sort(coll.compare), test: (r, v) => (str(r['柜号']) || '（无柜号/终端）') === v },
    { key: '_q', label: '筛选', opts: () => ['重名', '没有连线', '有端口备注'], test: (r, v) => v === '重名' ? (S.idx.devNameCount.get(lc(r['设备名'])) || 0) > 1 : v === '没有连线' ? S.idx.connCount.get(r._id) === 0 : /端口情况|不亮灯|？？/.test(str(r['备注'])) },
  ],
  links: [
    { key: '_area', label: '区域', opts: () => S.idx.areas, test: (r, v) => [dev(r['A端设备']), dev(r['B端设备'])].some(d => d && d['区域'] === v) },
    { key: '状态', label: '状态', opts: () => S.state.options['状态'] || [] },
    { key: '线缆类型', label: '线缆', opts: () => S.state.options['线缆类型'] || [] },
    { key: '_chk', label: '检查', opts: () => ['有问题', 'OK'], test: (r, v) => { const c = S.idx.check.get(r._id); return v === 'OK' ? c === 'OK' : c && c !== 'OK'; } },
    { key: '_q', label: '筛选', opts: () => ['含“未记录”端口', '跨区域'], test: (r, v) => { if (v === '跨区域') { const a = dev(r['A端设备']), b = dev(r['B端设备']); return a && b && a['区域'] !== b['区域']; } return r['A端端口'] === '未记录' || r['B端端口'] === '未记录'; } },
  ],
  checks: [
    { key: '区域', label: '区域', opts: () => S.idx.areas },
    { key: '类别', label: '类别', opts: () => S.state.options['核对类别'] || [] },
    { key: '_q', label: '筛选', opts: () => ['未核对', '已核对'], test: (r, v) => v === '未核对' ? !str(r['现场核对结果']) : !!str(r['现场核对结果']) },
  ],
  routes: [
    { key: '层级', label: '层级', opts: () => S.state.options['光缆层级'] || [] },
    { key: '状态', label: '状态', opts: () => S.state.options['去向状态'] || ['已记录', '待核实'] },
  ],
  ips: [
    { key: '_net', label: '网段', opts: ipNets, test: (r, v) => ipNet(r['IP 地址']) === v },
    { key: '区域', label: '区域', opts: () => S.idx.areas },
    { key: '状态', label: '状态', opts: () => S.state.options['IP状态'] || [] },
    { key: '_chk', label: '检查', opts: () => ['有问题', 'OK'], test: (r, v) => (S.idx.check.get(r._id) === 'OK') === (v === 'OK') },
  ],
};
function computedVal(sheet, r, col) {
  if (sheet === 'devices' && col === '连接数') return S.idx.connCount.get(r._id);
  if ((sheet === 'links' || sheet === 'ips') && col === '检查') return S.idx.check.get(r._id);
  return r[col];
}
function filteredRows(sheet) {
  const u = UI[sheet]; let R = rows(sheet).slice();
  for (const f of FILTERS[sheet]) {
    const v = u.f[f.key]; if (!v) continue;
    R = R.filter(r => f.test ? f.test(r, v) : str(r[f.key]) === v);
  }
  if (u.q) {
    const terms = lc(u.q).split(/\s+/).filter(Boolean);
    const en = LANG !== 'zh';
    R = R.filter(r => { const s = cols(sheet).map(c => { const v = computedVal(sheet, r, c); return en ? lc(v) + '\u0002' + lc(spec(sheet, c).computed ? trUI(str(v)) : disp(sheet, c, v)) : lc(v); }).join('\u0001'); return terms.every(t => s.includes(t)); });
  }
  if (u.sort) {
    const { col, dir } = u.sort;
    if (col === 'IP 地址') R.sort((a, b) => dir * ((ipNum(a[col]) - ipNum(b[col])) || 0));
    else R.sort((a, b) => dir * coll.compare(str(computedVal(sheet, a, col)), str(computedVal(sheet, b, col))));
  }
  return R;
}
function buildSheetView(sheet) {
  const v = $('#v-' + sheet);
  v.innerHTML = `<div class="fbar"><input type="search" placeholder="搜索（空格分隔多个词）" id="q-${sheet}" aria-label="搜索">
    <span id="f-${sheet}" style="display:contents"></span><span class="n" id="n-${sheet}"></span><span class="spacer"></span>
    ${sheet === 'ips' ? ipToolbar() : ''}${sheet === 'links' && HOST && !S.readOnlyHard ? '<button class="btn sm" id="renumber" type="button">线缆重新编号</button>' : ''}<button class="btn sm" id="clr-${sheet}">清除筛选</button><button class="btn sm primary" id="add-${sheet}">＋ 新增一行</button></div>
    ${sheetSelectionBar(sheet)}
    <div class="scroll" id="sc-${sheet}"><table class="grid" id="g-${sheet}"></table></div>`;
  const q = $('#q-' + sheet); q.value = UI[sheet].q;
  let tmr; q.oninput = () => { clearTimeout(tmr); tmr = setTimeout(() => { UI[sheet].q = q.value; renderGrid(sheet); }, 160); };
  $('#clr-' + sheet).onclick = () => { UI[sheet] = { q: '', f: {}, sort: null }; buildSheetView(sheet); };
  $('#add-' + sheet).onclick = () => rowForm(sheet, null, {});
  if (sheet === 'ips') bindIpToolbar();
  if ($('#renumber', v)) $('#renumber', v).onclick = openRenumber;
  renderFilters(sheet); renderGrid(sheet);
  const g = $('#g-' + sheet);
  g.addEventListener('click', e => onGridClick(sheet, e));
  if(ROW_SELECTION[sheet])bindSheetSelection(sheet,g);
}
function renderFilters(sheet) {
  const box = $('#f-' + sheet); const u = UI[sheet];
  box.innerHTML = FILTERS[sheet].map(f => {
    const opts = f.opts();
    const m = LANG !== 'zh' ? (f.key === '_area' ? 'term' : i18nMode(sheet, f.key)) : '';
    return `<label>${esc(f.label)}<select data-f="${esc(f.key)}"><option value="">全部</option>${opts.map(o => { const t = m ? dataEn(o, m) : o; return `<option value="${esc(o)}"${u.f[f.key] === o ? ' selected' : ''}${t !== o ? ' data-raw="1"' : ''}>${esc(t)}</option>`; }).join('')}</select></label>`;
  }).join('');
  $$('select', box).forEach(s => s.onchange = () => { u.f[s.dataset.f] = s.value; if (sheet === 'devices' && s.dataset.f === '区域') { u.f['柜号'] = ''; renderFilters(sheet); } renderGrid(sheet); });
}
function cellHTML(sheet, r, col) {
  const sp = spec(sheet, col); const v = computedVal(sheet, r, col);
  if (sp.computed) {
    if (col === '检查') return `<td class="cmp ${v === 'OK' ? 'good' : v ? 'bad' : ''}">${esc(v)}</td>`;
    return `<td class="cmp">${esc(v)}</td>`;
  }
  let cls = 'ed' + (sp.long ? ' wrap' : ' nowrap') + (sp.mono ? ' mono' : '');
  const shown = disp(sheet, col, v), trd = str(shown) !== str(v);
  let inner = esc(shown);
  if (sheet === 'devices' && col === '设备名') {
    if ((S.idx.devNameCount.get(lc(v)) || 0) > 1) cls += ' dup';
    inner += ` <button class="rowmenu" data-go="dev" title="查看设备与前面板">↗</button>`;
  } else if (sp.dev && str(v)) {
    if (!dev(v)) inner = `<span class="bad">${inner}</span>`;
    else inner += ` <button class="rowmenu" data-go="dev" data-col="${esc(col)}" title="查看设备">↗</button>`;
  } else if (sheet === 'routes' && col === '起点' && dev(v)) {
    inner += ` <button class="rowmenu" data-go="dev" data-col="起点" title="查看设备">↗</button>`;
  }
  // cell text is shown through disp(); the on-the-fly translator leaves it alone
  return `<td class="${cls}" data-c="${esc(col)}" data-raw="1"${trd ? ` title="${esc('中文：' + str(v))}"` : ''} style="min-width:${Math.min(sp.w || 120, 260)}px">${inner}</td>`;
}
function renderGrid(sheet) {
  const g = $('#g-' + sheet); if (!g) return;
  const sc = $('#sc-' + sheet); const top = sc ? sc.scrollTop : 0;
  const C = cols(sheet), u = UI[sheet];
  const R = filteredRows(sheet);
  const selectable=!!ROW_SELECTION[sheet];
  const selectHead=selectable?selectionHead(sheet):'';
  const head = `<thead><tr>${selectHead}<th></th>${C.map(c => `<th data-sort="${esc(c)}" class="${spec(sheet, c).computed ? 'computed' : ''}" title="${spec(sheet, c).computed ? '自动计算，不能编辑' : '点击排序'}">${esc(c)}${u.sort && u.sort.col === c ? `<span class="sort"> ${u.sort.dir > 0 ? '▲' : '▼'}</span>` : ''}</th>`).join('')}</tr></thead>`;
  const all = rows(sheet);
  const body = R.map(r => {
    const st = sheet === 'links' || sheet === 'routes' || sheet === 'ips' ? str(r['状态']) : '';
    const cls = st === '待核实' ? 'pending' : st === '未在用' ? 'unused' : '';
    return `<tr data-id="${r._id}" class="${cls}">${selectable?selectionCell(sheet,r):''}<td class="rn"><button class="rowmenu" data-menu="1" title="行操作">⋯</button>${all.indexOf(r) + 2}</td>${C.map(c => cellHTML(sheet, r, c)).join('')}</tr>`;
  }).join('');
  g.innerHTML = head + `<tbody>${body}</tbody>` + (R.length ? '' : `<tbody><tr><td colspan="${C.length+(selectable?2:1)}" class="empty-note">${sheet === 'ips' && !all.length ? '还没有 IP 记录。点“导入 IP 表”选你的 Excel，或点“从设备清单提取”。' : '没有符合条件的行'}</td></tr></tbody>`);
  if(selectable)syncSheetSelection(sheet,R);
  $('#n-' + sheet).textContent = `${R.length} / ${all.length} 行`;
  if (sc) sc.scrollTop = top;
  $$('th[data-sort]', g).forEach(th => th.onclick = () => {
    const c = th.dataset.sort; const s = u.sort;
    u.sort = !s || s.col !== c ? { col: c, dir: 1 } : s.dir > 0 ? { col: c, dir: -1 } : null; renderGrid(sheet);
  });
}
function rowById(sheet, id) { return rows(sheet).find(r => r._id === id); }
function onGridClick(sheet, e) {
  const tr = e.target.closest('tr[data-id]'); if (!tr) return;
  const r = rowById(sheet, tr.dataset.id); if (!r) return;
  const go = e.target.closest('[data-go]');
  if (go) {
    e.stopPropagation();
    const col = go.dataset.col || '设备名'; const d = dev(r[col]); if (d) openDevice(d['设备名']); return;
  }
  if (e.target.closest('[data-menu]')) { rowMenu(sheet, r, e.clientX, e.clientY); return; }
  const td = e.target.closest('td.ed'); if (!td) return;
  if (S.readOnlyHard) return;
  startEdit(sheet, r, td.dataset.c, td);
}
function rowMenu(sheet, r, x, y) {
  const items = [];
  if (sheet === 'devices') items.push({ label: '查看设备 / 前面板', fn: () => openDevice(r['设备名']) }, { label: '新增一条从此设备出发的连线', fn: () => rowForm('links', null, { 'A端设备': r['设备名'] }) });
  if (sheet === 'devices') items.push({label:T('应用设备模板…'),fn:()=>rowForm(sheet,r)});
  if (sheet === 'links') {
    if (dev(r['A端设备'])) items.push({ label: '追线（从 A 端）', fn: () => openTrace(r['A端设备'], firstAtom(r['A端端口'])) });
    if (dev(r['B端设备'])) items.push({ label: '追线（从 B 端）', fn: () => openTrace(r['B端设备'], firstAtom(r['B端端口'])) });
    const a = dev(r['A端设备']); if (a && a['区域']) items.push({ label: '在区域图中查看', fn: () => showArea(a['区域'], r._id) });
  }
  items.push({ label: '用表单编辑这一行', fn: () => rowForm(sheet, r) });
  items.push({ label: '复制为新行', fn: () => { const c = { ...r }; delete c._id; if (sheet === 'links') { c['线缆编号'] = suggestLinkId(r['A端设备'], r['B端设备'], r['线缆类型']); delete c[OLD_NO]; } if (sheet === 'devices') c['设备名'] = r['设备名'] + '（副本）'; rowForm(sheet, null, c, rows(sheet).indexOf(r) + 1); } });
  items.push({ label: sheet === 'devices' ? T('在下方插入设备') : '在下方插入空行', fn: () => { if (sheet === 'devices') { rowForm(sheet, null, { '区域': r['区域'], '柜号': r['柜号'] }, rows(sheet).indexOf(r) + 1); return; } const nr = blankRow(sheet); commit([{ t: 'ins', sheet, row: nr, index: rows(sheet).indexOf(r) + 1 }], '插入行'); } });
  items.push({ label: '删除这一行', danger: true, fn: () => deleteRow(sheet, r) });
  popMenu(x, y, items);
}
function firstAtom(p) { const a = portAtoms(p); return a.length ? a[0] : null; }
async function deleteRow(sheet, r) {
  const line = rows(sheet).indexOf(r) + 2, nm = v => esc(nmEn(v));
  let msg = L3(`删除 ${SHEET_TITLE[sheet]} 第 ${line} 行？`, `Delete row ${line} of ${T(SHEET_TITLE[sheet])}?`, `Obrisati red ${line} (${T(SHEET_TITLE[sheet])})?`);
  if (sheet === 'devices') {
    const n = linksOf(r['设备名']).length;
    msg = `${L3('删除设备', 'Delete device', 'Obrisati uređaj')} <b>${nm(r['设备名'])}</b>？` + (n ? '<br>' + L3(`连接表里有 <b>${n}</b> 条连线用到它，删除后这些连线会显示“设备不在清单”。`, `<b>${n}</b> connections use it; they will be marked “device not in list”.`, `Koristi se u vezama: <b>${n}</b>; biće označene „uređaj nije u spisku”.`) : '');
  }
  if (sheet === 'links') msg = `${L3('删除连线', 'Delete connection', 'Obrisati vezu')} <b class="mono">${esc(r['线缆编号'] || T('无编号'))}</b>：${nm(r['A端设备'])} ${nm(r['A端端口'])} → ${nm(r['B端设备'])} ${nm(r['B端端口'])}？`;
  if (!(await confirmBox('删除', msg + '<br><span style="color:var(--muted);font-size:12px">可以用“撤销”恢复。</span>', '删除', true))) return;
  commit([{ t: 'del', sheet, row: r, index: rows(sheet).indexOf(r) }], '删除行');
}

/* ---------- inline editor ---------- */
let editing = null;
function startEdit(sheet, r, col, td) {
  finishEdit(true);
  if (sheet==='devices'&&templateOnlyDevice(r['类型'])&&['类型','端口配置'].includes(col)) {
    rowForm(sheet,r);
    return;
  }
  const sp = spec(sheet, col); const box = $('#cellEditor');
  const rect = td.getBoundingClientRect();
  let el;
  const val = str(r[col]);
  if (sp.sel || sp.selList) {
    el = document.createElement('select'); el.setAttribute('data-raw', '1');
    el.innerHTML = selectOptionsHTML(sheet, col, r, val);
  } else if (sp.long) {
    el = document.createElement('textarea'); el.value = str(disp(sheet, col, val));
  } else {
    el = document.createElement('input'); el.value = str(disp(sheet, col, val)); el.type = sp.date ? 'text' : 'text';
    if (sp.combo) el.setAttribute('list', dlFor('dl-edit', sheet, col, optionList(sheet, col, r)));
    if (sp.date) el.placeholder = 'YYYY-MM-DD';
  }
  el.id = 'cellEditorInput';
  box.innerHTML = ''; box.append(el);
  const w = Math.max(rect.width, sp.long ? 320 : 160);
  const h = sp.long ? Math.max(rect.height, 96) : Math.max(rect.height, 30);
  box.style.left = Math.min(rect.left, innerWidth - w - 8) + 'px'; box.style.top = Math.min(rect.top, innerHeight - h - 8) + 'px';
  box.style.width = w + 'px'; box.style.height = h + 'px'; box.style.display = 'block';
  editing = { sheet, r, col, el, t0: Date.now() };
  el.focus(); if (el.select && el.tagName !== 'SELECT') el.select();
  el.addEventListener('keydown', e => {
    if (e.key === 'Escape') { e.preventDefault(); finishEdit(false); }
    else if (e.key === 'Enter' && !(el.tagName === 'TEXTAREA' && e.shiftKey)) { e.preventDefault(); finishEdit(true); }
    else if (e.key === 'Tab') {
      e.preventDefault(); const ctx = { sheet, id: r._id, col }; finishEdit(true);
      const C = editCols(sheet); const i = C.indexOf(ctx.col) + (e.shiftKey ? -1 : 1);
      if (i >= 0 && i < C.length) { const td2 = $(`#g-${sheet} tr[data-id="${ctx.id}"] td[data-c="${CSS.escape(C[i])}"]`); const r2 = rowById(sheet, ctx.id); if (td2 && r2) startEdit(sheet, r2, C[i], td2); }
    }
  });
  if (el.tagName === 'SELECT') el.addEventListener('change', () => {
    if (el.value !== NEW_OPT) { finishEdit(true); return; }
    const ctx = editing; editing = null; $('#cellEditor').style.display = 'none';
    addOptionDialog(sp.sel, zh => setCellOps(ctx.sheet, ctx.r, ctx.col, zh), `${SHEET_TITLE[ctx.sheet]}：${ctx.col}`);
  });
  el.addEventListener('blur', () => setTimeout(() => { if (editing && editing.el === el) finishEdit(true); }, 80));
}
function finishEdit(save) {
  if (!editing) return;
  const { sheet, r, col, el } = editing; editing = null;
  $('#cellEditor').style.display = 'none';
  if (!save) return;
  let v = el.value; if (v === NEW_OPT) return;
  if (el.tagName !== 'SELECT') v = editBack(sheet, col, v, r[col], r);
  if (spec(sheet, col).num && /^\d+$/.test(v.trim())) v = +v.trim(); else v = typeof v === 'string' ? v.replace(/\s+$/, '') : v;
  if (sheet==='devices'&&col==='类型'&&templateOnlyDevice(v)&&v!==r['类型']) {
    rowForm(sheet,r,{'类型':v});
    return;
  }
  const ops = setCellOps(sheet, r, col, v);
  if (sheet === 'devices' && col === '设备名' && ops.length && (!str(v).trim() || deviceNameTaken(v, r))) {
    toast(T(str(v).trim() ? '设备名和已有设备重复' : '设备名不能为空'), true); return;
  }
  if (sheet === 'devices' && ops.length && (col === '区域' || col === '柜号')) {
    const name = confirmDeviceMove(r, col === '区域' ? v : r['区域'], col === '柜号' ? v : r['柜号']);
    if (name) ops.push(...setCellOps(sheet, r, '设备名', name));
  }
  if (ops.length) {
    commit(ops, `${SHEET_TITLE[sheet]}：${col}`);
    if (sheet === 'devices' && col === '设备名' && ops.length > 1) toast(L3(`已同步更新 ${ops.length - 1} 处引用了旧设备名的单元格`, `Updated ${ops.length - 1} references to the old device name`, `Ažurirano mesta sa starim nazivom: ${ops.length - 1}`));
  }
}
document.addEventListener('scroll', e => { if (editing && Date.now() - editing.t0 > 400 && !$('#cellEditor').contains(e.target)) finishEdit(true); }, true);


/* ---------- drop-down lists: bindings, adding, renaming, glossary helpers ---------- */
// lists added for columns that used to be free text; filled from the values already in the sheet
const EXTRA_LISTS = { '核对类别': ['checks', '类别'], '图表处理': ['checks', '图表里的处理'], '光缆层级': ['routes', '层级'], '去向状态': ['routes', '状态'], 'IP状态': ['ips', '状态'] };
function ensureOptionLists(st) {
  st.options = st.options || {};
  for (const [key, [k, c]] of Object.entries(EXTRA_LISTS)) {
    if (Array.isArray(st.options[key]) && st.options[key].length) continue;
    const vals = [];
    for (const r of ((st.sheets || {})[k] || { rows: [] }).rows) { const v = str(r[c]).trim(); if (v && !vals.includes(v)) vals.push(v); }
    if (key === '去向状态') for (const v of ['已记录', '待核实']) if (!vals.includes(v)) vals.push(v);
    if (key === 'IP状态') for (const v of IP_STATUS) if (!vals.includes(v)) vals.push(v);
    st.options[key] = vals;
  }
}
// values the program itself tests for (drawing, checks, colours): their Chinese stays fixed, the English can change
const LOCKED_OPTS = {
  '设备类型': ['交换机', 'ODF', '光纤收发器', '视频光端机', 'PLC', '工控机', '服务器', '存储', '摄像头', 'NVR'],
  '状态': ['已核实', '待核实', '未在用'], '是/否': ['是', '否'], '去向状态': ['已记录', '待核实'], 'IP状态': IP_STATUS,
};
const isLockedOpt = (key, v) => (LOCKED_OPTS[key] || []).includes(v);
const NEW_OPT = '__new_option__';
function optBindings(key) {
  const out = [];
  for (const k of SHEET_KEYS) for (const c of Object.keys(COLSPEC[k])) if (COLSPEC[k][c].sel === key) out.push([k, c]);
  return out;
}
function optUsage(key, v) {
  let n = 0;
  for (const [k, c] of optBindings(key)) for (const r of rows(k)) if (str(r[c]) === v) n++;
  if (key === '是/否') for (const d of S.state.drawing || []) if (str(d['选择']) === v) n++;
  return n;
}
function glossFind(lines, zh) { return lines.findIndex(l => { const i = l.indexOf('='); return i > 0 && l.slice(0, i).trim() === zh; }); }
// set (or with an empty en: remove) the entry for zh; oldZh renames an entry
function glossPut(txt, zh, en, oldZh) {
  const L = txt.split('\n'); let i = glossFind(L, oldZh != null ? oldZh : zh);
  if (oldZh != null && oldZh !== zh) { const j = glossFind(L, zh); if (j >= 0 && j !== i) { L.splice(j, 1); if (i > j) i--; } }
  if (!en) { if (i >= 0) L.splice(i, 1); return L.join('\n'); }
  const line = `${zh} = ${en}`;
  if (i >= 0) L[i] = line; else L.push(line);
  return L.join('\n');
}
const glossOp = (next, lang = glossLang()) => ({ t: 'meta', key: GLOSS_KEY[lang], old: JSON.stringify(S.state[GLOSS_KEY[lang]] ?? null), val: JSON.stringify(next) });
const glossEnOf = (zh, lang = glossLang()) => { const L = glossText(lang).split('\n'), i = glossFind(L, zh); return i < 0 ? '' : L[i].slice(L[i].indexOf('=') + 1).trim(); };
const optionsOp = next => ({ t: 'meta', key: 'options', old: JSON.stringify(S.state.options), val: JSON.stringify(next) });
function optionAddError(key, zh) {
  if (!zh) return T('请填写选项');
  if (zh.includes('=')) return T('选项里不能有“=”');
  if ((S.state.options[key] || []).includes(zh)) return T('这个选项已经有了');
  return '';
}
function addOptionOps(key, zh, en, lang = glossLang()) {
  const next = JSON.parse(JSON.stringify(S.state.options || {})); (next[key] = next[key] || []).push(zh);
  const ops = [optionsOp(next)];
  if (en && en !== zh) ops.push(glossOp(glossPut(glossText(lang), zh, en), lang));
  return ops;
}
function renameOptionOps(key, oldV, newV) {
  const next = JSON.parse(JSON.stringify(S.state.options)); next[key] = (next[key] || []).map(x => x === oldV ? newV : x);
  const ops = [optionsOp(next)];
  for (const [k, c] of optBindings(key)) for (const r of rows(k)) if (str(r[c]) === oldV) ops.push({ t: 'set', sheet: k, id: r._id, col: c, old: r[c], val: newV });
  for (const lang of ['en', 'sr']) if (glossFind(glossText(lang).split('\n'), oldV) >= 0) ops.push(glossOp(glossPut(glossText(lang), newV, glossEnOf(oldV, lang), oldV), lang));
  if (key === '设备类型' && S.state.templates.some(t => t['类型'] === oldV))
    ops.push(deviceMeta('templates', S.state.templates.map(t => t['类型'] === oldV ? { ...t, '类型': newV } : t)));
  if (key === '区域') {
    if (prefixOf(oldV)) {
      const prefixes = { ...S.state.areaPrefix, [newV]: prefixOf(oldV) };
      delete prefixes[oldV];
      ops.push(deviceMeta('areaPrefix', prefixes));
    }
    const N = S.state.cableNaming;
    if (N && Object.hasOwn(N.areas, oldV))
      ops.push(deviceMeta('cableNaming', { ...N, areas: Object.fromEntries(Object.entries(N.areas).map(([a, w]) => [a === oldV ? newV : a, w])) }));
    if (S.state.cabinets.some(c => c['区域'] === oldV))
      ops.push(deviceMeta('cabinets', S.state.cabinets.map(c => c['区域'] === oldV ? { ...c, '区域': newV } : c)));
    const a = S.state.aliases != null ? S.state.aliases : DEFAULT_ALIASES;
    const na = a.split('\n').map(l => { const i = l.indexOf('='); return i > 0 && l.slice(0, i).trim() === oldV ? newV + ' =' + l.slice(i + 1) : l; }).join('\n');
    if (na !== a) ops.push({ t: 'meta', key: 'aliases', old: JSON.stringify(S.state.aliases ?? null), val: JSON.stringify(na) });
  }
  return ops;
}
// <option>s for a drop-down cell; labels in the interface language, values stay as stored
function selectOptionsHTML(sheet, col, row, val) {
  const sp = spec(sheet, col), opts = optionList(sheet, col, row);
  const all = opts.includes(val) || !val ? opts : [val, ...opts];
  return `<option value=""></option>` + all.map(o => `<option value="${esc(o)}"${o === val ? ' selected' : ''}>${esc(disp(sheet, col, o))}</option>`).join('')
    + (sp.sel ? `<option value="${NEW_OPT}">${esc(T('＋ 新增选项…'))}</option>` : '');
}
// suggestions for a text field: in English mode the English names themselves (typed back with editBack)
function dlFor(id, sheet, col, list) { return datalist(id, LANG !== 'zh' ? [...new Set(list.map(x => str(disp(sheet, col, x))))] : list); }
// “＋ 新增选项…” chosen in a cell
function addOptionDialog(key, moreOps, label) {
  const wrap = document.createElement('div'); wrap.className = 'form';
  wrap.innerHTML = `<label>列表</label><div><b>${esc(key)}</b></div><label for="noZh">中文</label><input id="noZh"><label for="noEn">${LANG === 'sr' ? 'Srpski' : 'English'}</label><input id="noEn">
    <div class="help">中文空着时直接用英文作为选项。也可以在“词库”页里改。</div>`;
  openModal({
    title: '新增下拉选项', body: wrap,
    onOpen: b => $$('input', b).forEach(i => i.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); $('#mFoot .btn.primary').click(); } })),
    buttons: [{ label: '取消' }, {
      label: '添加', primary: true, onClick: () => {
        const en = $('#noEn').value.trim(); let zh = $('#noZh').value.trim(); if (!zh) zh = en;
        const err = optionAddError(key, zh); if (err) { toast(err, true); return false; }
        commit(addOptionOps(key, zh, en).concat(moreOps ? moreOps(zh) : []), label || '新增下拉选项');
      },
    }],
  });
}
// the same inside the row form (the form is already the modal, so the fields open under the drop-down)
function inlineNewOption(sel, sheet, data) {
  const key = sel.dataset.list, c = sel.dataset.c;
  sel.value = data[c] || '';
  let box = sel.nextElementSibling; if (box && box.classList.contains('optadd')) box.remove();
  box = document.createElement('div'); box.className = 'optadd';
  box.innerHTML = `<input placeholder="新选项（中文）" aria-label="中文"><input placeholder="English" aria-label="English"><button class="btn sm primary" type="button">添加</button><button class="btn sm" type="button">取消</button>`;
  sel.after(box);
  const [zi, ei, ok, no] = box.children; zi.focus();
  no.onclick = () => box.remove();
  ok.onclick = () => {
    const en = ei.value.trim(); let zh = zi.value.trim(); if (!zh) zh = en;
    const err = optionAddError(key, zh); if (err) { toast(err, true); return; }
    commit(addOptionOps(key, zh, en), '新增下拉选项');
    sel.innerHTML = selectOptionsHTML(sheet, c, data, zh); sel.value = zh; box.remove();
    sel.dispatchEvent(new Event('change', { bubbles: true }));
  };
  [zi, ei].forEach(x => x.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); ok.click(); } else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); box.remove(); sel.focus(); } }));
}

function deviceTemplateFormHTML() {
  return `<label for="dev-template">${esc(T('设备模板'))}</label>
    <select id="dev-template" data-raw="1"></select>
    <div class="help" id="dev-template-preview" data-raw="1"></div>
    <div class="help template-mapping" id="dev-template-mapping" data-raw="1"></div>
    <div class="help" id="dev-template-feedback" role="status" data-raw="1"></div>`;
}

function bindDeviceTemplateForm(wrap, row, fieldId, onChange) {
  const pick = $('#dev-template',wrap), ports = $('#'+fieldId('端口配置'),wrap);
  const preview = $('#dev-template-preview',wrap), mapPanel = $('#dev-template-mapping',wrap);
  const feedback = $('#dev-template-feedback',wrap);
  const pickedPorts = new Map();
  let currentType = null, previousConfig = null, applied = false;
  const changed = d => d['类型']!==str(row['类型'])
    || templatePortKey(d['端口配置'])!==templatePortKey(row['端口配置']);
  const planFor = d => {
    if (templateOnlyDevice(d['类型'])&&!matchingDeviceTemplate(d['类型'],d['端口配置'])) {
      return { issue:T('设备规格须匹配现有模板'), ops:[], choices:[] };
    }
    if (!applied&&!(templateOnlyDevice(d['类型'])&&changed(d))) return {issue:'',ops:[],choices:[]};
    const plan = templatePortPlan(row,d['类型'],d['端口配置'],pickedPorts);
    return { issue:templatePlanIssue(plan,pickedPorts), ops:plan.ops, choices:plan.choices };
  };
  const refresh = d => {
    const type = d['类型'], config = d['端口配置'];
    if (type!==currentType) {
      applied=false;
      pickedPorts.clear();
      pick.innerHTML = `<option value="">${esc(T('选择模板'))}</option>` + S.state.templates.map((t,i) =>
        t['类型']===type ? `<option value="${i}">${esc(templateLabel(t))}</option>` : '').join('');
    }
    if (type!==currentType||config!==previousConfig) {
      const selected = pick.value!=='' ? S.state.templates[+pick.value] : null;
      if (!selected||selected['类型']!==type||selected['端口配置']!==config) {
        const match = matchingDeviceTemplate(type,config);
        pick.value = match ? str(S.state.templates.indexOf(match)) : '';
      }
      currentType=type;
      previousConfig=config;
    }
    ports.readOnly = templateOnlyDevice(type);
    portPreview(preview,config);
    const result=planFor(d);
    const options = result.choices.map(({atom,candidates,stack,selected}) => {
      if (stack) {
        const L=stackSplitLabels(stack);
        return `<label class="template-map-row"><span>${esc(L.label)}</span><select data-old-port="${esc(atom)}" aria-label="${esc(L.label)}" data-raw="1">
          ${namedOptions(candidates,selected,v=>L[v])}</select></label>`;
      }
      const old=nmEn(atom);
      return `<label class="template-map-row"><span>${esc(old)}</span><select data-old-port="${esc(atom)}" aria-label="${esc(T('选择对应端口')+' '+old)}" data-raw="1">
        <option value="">${esc(T('选择对应端口'))}</option>${namedOptions(candidates,pickedPorts.get(atom),nmEn)}</select></label>`;
    }).join('');
    if (mapPanel.dataset.rendered!==options) {
      mapPanel.dataset.rendered=options;
      mapPanel.innerHTML=options;
    }
    const help = ports.readOnly ? T('OFD 和交换机的端口配置由设备模板填写') : '';
    const stackNote = result.choices.some(c=>c.stack) ? ' · '+T('设备备注、光缆去向、待核对清单里写的旧端口号不会自动改') : '';
    feedback.textContent = result.issue || (result.ops.length
      ? `${T('将同步更新连线端点')} · ${result.ops.length}${stackNote}` : help);
    feedback.classList.toggle('template-error',!!result.issue);
  };
  pick.addEventListener('change',()=>{
    const selected=pick.value==='' ? null : S.state.templates[+pick.value];
    applied=!!selected;
    pickedPorts.clear();
    if(selected) ports.value=selected['端口配置'];
    onChange();
  });
  mapPanel.addEventListener('change',e=>{
    if(e.target.dataset.oldPort===undefined)return;
    pickedPorts.set(e.target.dataset.oldPort,e.target.value);
    onChange();
  });
  return {refresh,planFor};
}

/* ---------- row form (add / edit) ---------- */
function rowForm(sheet, row, prefill = {}, insertAt) {
  if (sheet === 'devices' && !row) { newDeviceDialog(prefill, insertAt); return; }
  const C = editCols(sheet); const isNew = !row;
  const data = {}; C.forEach(c => data[c] = str(row ? row[c] : prefill[c] ?? ''));
  if (sheet==='devices'&&prefill['类型']) data['类型']=prefill['类型'];
  if (isNew && sheet === 'links') { if (!data['状态']) data['状态'] = '已核实'; if (!data['线缆编号'] && data['A端设备']) data['线缆编号'] = suggestLinkId(data['A端设备'], data['B端设备'], data['线缆类型']); }
  if (isNew && sheet === 'checks' && !data['序号']) data['序号'] = String(Math.max(0, ...rows('checks').map(r => +r['序号'] || 0)) + 1);
  const wrap = document.createElement('div'); wrap.className = 'form';
  const fieldId = c => 'ff-' + C.indexOf(c);
  const ctl = c => {
    const sp = spec(sheet, c), v = data[c], id = fieldId(c);
    if (sp.sel || sp.selList) return `<select id="${id}" data-c="${esc(c)}" data-raw="1"${sp.sel ? ` data-list="${esc(sp.sel)}"` : ''}>${selectOptionsHTML(sheet, c, data, v)}</select>`;
    if (sp.long) return `<textarea id="${id}" data-c="${esc(c)}" rows="2">${esc(disp(sheet, c, v))}</textarea>`;
    const list = sp.combo ? ` list="${dlFor('dl-' + id, sheet, c, optionList(sheet, c, data))}"` : '';
    return `<input id="${id}" data-c="${esc(c)}" value="${esc(disp(sheet, c, v))}"${list}${sp.mono ? ' class="mono"' : ''}${sp.date ? ' placeholder="YYYY-MM-DD"' : ''}>`;
  };
  let html = sheet==='devices' ? deviceTemplateFormHTML() : '';
  if (sheet === 'links') {
    html += `<label for="${fieldId('线缆编号')}">线缆编号</label>${ctl('线缆编号')}`;
    html += `<h4>A 端</h4><label for="${fieldId('A端设备')}">设备</label>${ctl('A端设备')}<label for="${fieldId('A端端口')}">端口</label>${ctl('A端端口')}<div class="help" id="hA"></div>`;
    html += `<h4>B 端</h4><label for="${fieldId('B端设备')}">设备</label>${ctl('B端设备')}<label for="${fieldId('B端端口')}">端口</label>${ctl('B端端口')}<div class="help" id="hB"></div>`;
    html += `<h4>其他</h4>`;
    for (const c of C) if (!['线缆编号', 'A端设备', 'A端端口', 'B端设备', 'B端端口'].includes(c)) html += `<label for="${fieldId(c)}">${esc(c)}</label>${ctl(c)}${c === '线缆类型' ? '<div class="help" id="hT" data-raw="1"></div>' : ''}`;
    html += `<div></div><div class="err" id="chkPreview"></div><div class="device-inline-host" id="device-inline-host"></div>`;
  } else {
    for (const c of C) { html += `<label for="${fieldId(c)}">${esc(c)}</label>${ctl(c)}`; if (spec(sheet, c).help) html += `<div class="help">${esc(spec(sheet, c).help)}</div>`; }
    if (sheet === 'devices') html += `<div></div><div class="err" id="chkPreview"></div>`;
  }
  wrap.innerHTML = html;
  const base = {}; C.forEach(c => base[c] = data[c]);
  const read = () => { $$('[data-c]', wrap).forEach(el => { const c = el.dataset.c; if (el.value === NEW_OPT) return; const v = el.value.replace(/\s+$/, ''); data[c] = el.tagName === 'SELECT' ? v : editBack(sheet, c, v, base[c], data); }); };
  const templateForm = sheet==='devices' ? bindDeviceTemplateForm(wrap,row,fieldId,()=>refresh()) : null;
  const refresh = () => {
    read();
    if (sheet === 'links') {
      for (const s of ['A', 'B']) {
        const d = dev(data[s + '端设备']); const h = $('#h' + s, wrap);
        const inp = $('#' + fieldId(s + '端端口'), wrap);
        inp.setAttribute('list', dlFor('dl-' + fieldId(s + '端端口'), 'links', s + '端端口', optionList('links', s + '端端口', data)));
        if (!data[s + '端设备']) { h.textContent = ''; continue; }
        if (!d) {
          h.innerHTML = `<span style="color:var(--warn)">${esc(T('设备不在清单里，请先在设备清单登记'))}</span> <button class="btn sm" type="button" data-register="${s}">${esc(T('＋ 登记为新设备'))}</button>`;
          continue;
        }
        const ports = devPorts(d); const used = ports.filter(p => linksAtPort(d['设备名'], p).length);
        h.textContent = LANG !== 'zh'
          ? `${T(d['类型'] || '')} · ${nmEn(areaShort(d['区域']))} ${nmEn(d['柜号'] || '')} · ${L3('', 'ports in use', 'zauzeto portova')} ${used.length}/${ports.length}` + (d['类型'] === 'ODF' ? T('（ODF 同一端口可登记两次：前面板跳线 + 后面光缆）') : '')
          : `${d['类型'] || ''} · ${areaShort(d['区域'])} ${d['柜号'] || ''} · 端口 ${used.length}/${ports.length} 在用` + (d['类型'] === 'ODF' ? '（ODF 同一端口可登记两次：前面板跳线 + 后面光缆）' : '');
      }
      const idEl = $('#' + fieldId('线缆编号'), wrap);
      // 线缆类型按两端自动填，手动选过就不再动
      const typeEl = $('#' + fieldId('线缆类型'), wrap), moved = ['A端设备', 'A端端口', 'B端设备', 'B端端口'].some(c => data[c] !== base[c]);
      if (typeEl && !typeEl.dataset.touched && (isNew || moved || !base['线缆类型'])) {
        const full = ['A', 'B'].every(s => data[s + '端端口'] && dev(data[s + '端设备'])), end = s => ({ dev: data[s + '端设备'], port: data[s + '端端口'] });
        const auto = full ? autoCable(end('A'), end('B'), base['线缆类型'], row ? row._id : '') : { type: base['线缆类型'], why: '' };
        typeEl.value = data['线缆类型'] = auto.type; $('#hT', wrap).textContent = auto.why && (auto.conflict ? '' : L3('自动分类：', 'Set automatically: ', 'Automatski: ')) + auto.why;
      }
      else if (typeEl && !typeEl.dataset.touched) { typeEl.value = data['线缆类型'] = base['线缆类型']; $('#hT', wrap).textContent = ''; } // 端口改回原样，类型也回来
      // 编号要看线缆类型，所以放在自动分类后面
      if (isNew && !idEl.dataset.touched && (data['A端设备'] || S.state.cableNaming)) { const s = suggestLinkId(data['A端设备'], data['B端设备'], data['线缆类型']); if (s || S.state.cableNaming) { idEl.value = s; data['线缆编号'] = s; } }
      // preview check against current data
      const tmp = { ...data, _id: '__tmp' };
      const L = rows('links').filter(l => !row || l._id !== row._id).concat([tmp]);
      const pu = new Map(), ic = new Map();
      for (const l of L) {
        countPorts(pu, l);
        const id = lc(l['线缆编号']); if (id) ic.set(id, (ic.get(id) || 0) + 1);
      }
      const c = checkLink(tmp, S.idx.devByName, pu, ic);
      const p = $('#chkPreview', wrap); p.textContent = c && c !== 'OK' ? '检查：' + c : ''; p.style.color = 'var(--warn)';
    } else if (sheet === 'devices') {
      const n = lc(data['设备名']); const p = $('#chkPreview', wrap);
      const clash = data['设备名'] !== str(row['设备名']) && deviceNameTaken(data['设备名'], row);
      p.textContent = !n ? T('设备名不能为空') : clash ? T('设备名和已有设备重复') : '';
      templateForm.refresh(data);
      const cab = $('#' + fieldId('柜号'), wrap); if (cab) cab.setAttribute('list', dlFor('dl-' + fieldId('柜号'), 'devices', '柜号', optionList('devices', '柜号', data)));
    }
  };
  wrap.addEventListener('click', e => {
    const b = e.target.closest('[data-register]');
    if (!b) return;
    const c = b.dataset.register + '端设备';
    registerDeviceInline($('#device-inline-host', wrap), data[c], r => {
      $('#' + fieldId(c), wrap).value = disp('links', c, r['设备名']);
      base[c] = r['设备名'];
      for (const side of ['A', 'B']) {
        const col = side + '端设备', input = $('#' + fieldId(col), wrap);
        input.setAttribute('list', dlFor('dl-' + fieldId(col), 'links', col, optionList('links', col, data)));
      }
      refresh();
    });
  });
  wrap.addEventListener('input', e => { if (!e.target.dataset.c) return; if (['线缆编号', '线缆类型'].includes(e.target.dataset.c)) e.target.dataset.touched = '1'; if (e.target.dataset.c === '线缆类型' && $('#hT', wrap)) $('#hT', wrap).textContent = ''; refresh(); });
  wrap.addEventListener('change', e => { const t = e.target; if (!t.dataset.c) return; if (t.tagName === 'SELECT' && t.value === NEW_OPT) { inlineNewOption(t, sheet, data); return; } refresh(); });
  openModal({
    title: (isNew ? '新增' : '编辑') + ' · ' + SHEET_TITLE[sheet], body: wrap, onOpen: refresh,
    buttons: [{ label: '取消' }, {
      label: isNew ? '添加' : '保存这一行', primary: true, onClick: () => {
        read();
        const templatePlan = templateForm?.planFor(data);
        if (templatePlan?.issue) { toast(templatePlan.issue,true); return false; }
        if (sheet === 'devices') {
          const name = data['设备名'].trim();
          if (!name || (name !== str(row['设备名']) && deviceNameTaken(name, row))) {
            toast(T(name ? '设备名和已有设备重复' : '设备名不能为空'), true); return false;
          }
          if (name === str(row['设备名'])) {
            const moved = confirmDeviceMove(row, data['区域'], data['柜号']);
            if (moved) data['设备名'] = moved;
          }
        }
        if (isNew) {
          const nr = blankRow(sheet); for (const c of C) nr[c] = spec(sheet, c).num && /^\d+$/.test(data[c]) ? +data[c] : data[c];
          const at = insertAt != null ? insertAt : rows(sheet).length;
          commit([{ t: 'ins', sheet, row: nr, index: at }], '新增' + SHEET_TITLE[sheet]);
          flashRow(sheet, nr._id);
        } else {
          let ops = [];
          for (const c of C) { const v = spec(sheet, c).num && /^\d+$/.test(data[c]) ? +data[c] : data[c]; ops = ops.concat(setCellOps(sheet, row, c, v)); }
          if (templatePlan?.ops.length) ops.push(...templatePlan.ops);
          commit(ops, '编辑' + SHEET_TITLE[sheet]);
        }
      }
    }],
  });
}
function flashRow(sheet, id) {
  requestAnimationFrame(() => { const tr = $(`#g-${sheet} tr[data-id="${id}"]`); if (tr) { tr.classList.add('flash'); tr.scrollIntoView({ block: 'center' }); } });
}
