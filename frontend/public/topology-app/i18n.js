'use strict';
/* ===== interface language: 中文 / English =====
   The page is written in Chinese; in English mode every text node and title/placeholder is translated on the fly
   (exact phrases, a few number patterns, then the glossary for data terms such as areas, types and statuses).
   Data the user typed (device names, remarks) is left as it is. */
const VIEW_LANG_KEY = 'ptopo-view-language-v1';
const VIEW_LANGS = ['zh','en','sr'];
const isViewLanguage = v => VIEW_LANGS.includes(v);
function ledgerDefaultLanguage(state=S.state) { return isViewLanguage(state?.lang)?state.lang:'zh'; }
// inside the work-record system the language follows the system (HOST.lang, set in host.js)
function effectiveViewLanguage() { return (HOST&&HOST.lang)||browserViewLanguage||ledgerDefaultLanguage(); }

let LANG='zh', browserViewLanguage='';
try {
  const saved=localStorage.getItem(VIEW_LANG_KEY);
  if(isViewLanguage(saved))browserViewLanguage=saved;
} catch (_) {}

function languageName(code) { return { zh: '中文', en: 'English', sr: 'Srpski' }[code] || '中文'; }
// one of three texts, for sentences with numbers or names inside
const L3 = (zh, en, sr) => LANG === 'sr' ? sr : LANG === 'en' ? en : zh;
const uiDict = () => LANG === 'sr' ? UI_SR : UI_EN;

function syncViewLanguage() {
  const next=effectiveViewLanguage();
  if(next===LANG)return false;
  setLang(next);
  return true;
}

function changeBrowserLanguage(language) {
  browserViewLanguage=isViewLanguage(language)?language:'';
  try {
    if(browserViewLanguage)localStorage.setItem(VIEW_LANG_KEY,browserViewLanguage);
    else localStorage.removeItem(VIEW_LANG_KEY);
  } catch (_) {}
  if(syncViewLanguage())refreshCurrentRegisterView('',true);
  else if(CUR==='options')buildSettings();
}

function changeFileDefaultLanguage(value) {
  const old=ledgerDefaultLanguage();
  if(!isViewLanguage(value)||value===old)return;
  commit([{t:'meta',key:'lang',old:JSON.stringify(old),val:JSON.stringify(value)}],'修改文件默认语言');
}

function languageSettingsHTML() {
  const file=ledgerDefaultLanguage();
  const options=value=>VIEW_LANGS.map(l=>`<option value="${l}"${l===value?' selected':''}>${esc(languageName(l))}</option>`).join('');
  return `<div class="card save-history register-language">
    <h3>${esc(T('语言设置'))}</h3>
    <div class="language-setting-row">
      <label for="browser-view-language">${esc(T('本机界面语言'))}</label>
      <select id="browser-view-language" data-raw="1">
        <option value=""${browserViewLanguage?'':' selected'}>${esc(T('跟随台账默认语言'))}</option>
        ${options(browserViewLanguage)}
      </select>
    </div>
    <div class="hint">${esc(T('顶部语言按钮也只调整当前浏览器的显示。'))}</div>
    <div class="language-setting-row">
      <label for="file-default-language">${esc(T('文件默认语言'))}</label>
      <select id="file-default-language" data-raw="1">${options(file)}</select>
      <button class="btn sm" id="apply-file-language" type="button" disabled>${esc(T('应用文件默认语言'))}</button>
    </div>
    <div class="hint">${esc(T('首次打开台账时使用此语言。修改后请保存 HTML。'))}</div>
  </div>`;
}

function bindLanguageSettings() {
  const local=$('#browser-view-language'), file=$('#file-default-language'), apply=$('#apply-file-language');
  local.onchange=()=>changeBrowserLanguage(local.value);
  file.onchange=()=>{apply.disabled=file.value===ledgerDefaultLanguage()||!!S.readOnlyHard;};
  apply.onclick=()=>{if(!S.readOnlyHard)changeFileDefaultLanguage(file.value);};
}
const UI_EN = {
  ...{
  "请选择当前打开的原文件": "Select the original HTML file currently open",
  "浏览器尚未授权写回此文件": "The browser has not granted permission to write to this file",
  "原文件内容已变化，请重新打开后再保存，或使用另存为。": "The original file has changed. Reopen it before saving, or use Save as.",
  "已保存到原文件": "Saved to the original file",
  "副本已保存": "Copy saved"
},
  ...{
  "删除选中的设备": "Delete selected devices",
  "所选设备将从设备清单移除。连接表保留，引用缺失设备的连线会标记对应端设备不在清单。": "Selected devices will be removed from the device list. Connections are kept, and any endpoint with a missing device is flagged.",
  "删除选中的连线": "Delete selected connections",
  "删除选中的待核对记录": "Delete selected field checks",
  "连线记录": "connection records",
  "待核对记录": "field-check records",
  "光缆去向": "Fibre routes",
  "选择连线": "Select connection",
  "选择待核对记录": "Select field check",
  "由设备端口配置定义的端口在断开后会显示为空闲。": "Ports defined in the device configuration appear idle after their final connection is removed.",
  "这次只删除所选的核对事项。": "The selected field checks will be removed.",
  "如有对应的连接表记录，出图仍会使用该连线。": "An existing connection record will still be used when exporting the drawing."
},
  ...{
  "编辑光缆去向": "Edit fibre routes",
  "删除选中的光缆去向": "Delete selected fibre routes",
  "选择光缆去向": "Select fibre route",
  "删除后可用一次撤销恢复。": "One undo restores all selected records.",
  "行号": "Row",
  "记录已变更，请重新选择": "Records changed. Select the rows again."
},
  ...{
  "语言设置": "Language settings",
  "本机界面语言": "Language on this browser",
  "文件默认语言": "File default language",
  "跟随台账默认语言": "Follow the register default",
  "应用文件默认语言": "Apply file default",
  "顶部语言按钮也只调整当前浏览器的显示。": "The language button at the top also changes the display in this browser only.",
  "首次打开台账时使用此语言。修改后请保存 HTML。": "Use this language when opening the register for the first time. Save the HTML to keep changes."
},
  ...{
  "批量应用模板": "Apply templates in bulk",
  "取消设备选择": "Clear selection",
  "选择设备": "Select device",
  "选择当前筛选结果": "Select all filtered devices",
  "设备记录已变更": "The device record changed",
  "请选择这一类型的模板": "Select a template for this device type",
  "这一类型暂无模板": "No templates for this device type",
  "类型未填写": "No type recorded",
  "可以应用": "Ready to apply",
  "已是该模板": "Already matches",
  "待选模板": "Awaiting template",
  "需要确认": "Needs confirmation",
  "有冲突": "Conflict",
  "模板匹配状态": "Template status",
  "没有可以应用的设备或连线端口有冲突": "No devices are ready to apply, or a port conflict was found",
  "保存记录": "Save history",
  "首次保存后，改动摘要会显示在这里": "The change summary appears here after the first save",
  "发布保存": "Published save",
  "修改": "Edited",
  "行顺序变更": "Row order changed",
  "字段变更": "Columns changed",
  "套用模板规格的设备": "Device specifications updated to a template",
  "连线端点变更": "Connection endpoints changed",
  "Excel 导出格式": "Excel export format",
  "无数据改动": "No data changes",
  "保存时间": "Saved at",
  "保存方式": "Save method",
  "改动摘要": "Change summary",
  "总图布局": "Overview layout",
  "界面语言": "Interface language",
  "下载已发起，打开下载的 HTML 可查看本次保存记录。": "Download started. Open the downloaded HTML to see its save record."
},
  ...{
  "应用设备模板…": "Apply device template…",
  "模板缺少这些已接线端口": "The template is missing these connected ports",
  "应用后端口会冲突": "Applying this template would cause a port conflict",
  "请选择已接线端口的对应位置": "Choose the matching positions for the connected ports",
  "设备规格须匹配现有模板": "The device must match an existing template",
  "选择对应端口": "Choose matching port",
  "OFD 和交换机的端口配置由设备模板填写": "OFD and switch port configurations come from a device template",
  "将同步更新连线端点": "Connection endpoints to update",
  "设备备注、光缆去向、待核对清单里写的旧端口号不会自动改": "Old port numbers written in device remarks, fibre routes and field checks are not changed automatically",
  "有设备仍需要这套模板，请先给它选择另一套模板": "This is still the only matching template for a device. Apply another template to that device first.",
  "请为模板填写端口配置": "Enter a port configuration for the template"
},
  ...{
  "设备模板": "Device templates",
  "区域前缀": "Area prefixes",
  "选择模板": "Select a template",
  "在下方插入设备": "Insert device below",
  "＋ 新增柜号": "+ Add a cabinet",
  "新增柜号": "Add cabinet",
  "新柜号": "New cabinet",
  "无柜号（现场设备）": "No cabinet (field device)",
  "设备": "Devices",
  "英文名称": "English name",
  "名称": "Name",
  "简称": "Short code",
  "使用建议名称": "Use suggested name",
  "只有 IP 地址": "IP address only",
  "端口预览": "Port preview",
  "请先在词库中添加设备模板": "Add a device template in the dictionary first",
  "请选择设备模板，缺少的模板请先在词库添加": "Select a device template. Add missing templates in the dictionary.",
  "请选择区域": "Select an area",
  "请选择词库中的设备类型": "Select a device type from the dictionary",
  "请填写新柜号": "Enter the new cabinet name",
  "柜号不能包含斜杠": "Cabinet names cannot contain a slash",
  "请输入有效的 IP 地址": "Enter a valid IP address",
  "请填写区域前缀，前缀不能包含斜杠": "Enter an area prefix without a slash",
  "区域前缀不能包含斜杠": "Area prefixes cannot contain a slash",
  "请填写模板名称和简称": "Enter a template name and a short code",
  "简称不能包含斜杠": "Short codes cannot contain a slash",
  "设备模板名称重复": "That template name is already in use",
  "建议名称已存在，设备名保留": "The suggested name is already in use. The current device name was kept.",
  "同时更新设备名？": "Update the device name as well?",
  "同时更新这些设备名？": "Update these device names as well?",
  "这些设备的建议名称已存在，保留原名": "The suggested names are already in use. The following device names were kept.",
  "请填写有效且未使用的柜号": "Enter a valid cabinet name that is not in use",
  "来自设备清单": "From the device list",
  "新增设备": "Add device",
  "＋ 登记为新设备": "+ Register as a new device",
  "登记": "Register",
  "编辑设备模板": "Edit device template",
  "新增设备模板": "Add device template",
  "删除设备模板": "Delete device template",
  "修改柜号": "Rename cabinet",
  "删除柜号": "Delete cabinet",
  "全部区域": "All areas",
  "操作": "Actions",
  "匹配设备": "Matching devices",
  "改名": "Rename",
  "工作表缺少必填列": "The worksheet is missing required columns",
  "同一区域只能有一条前缀记录": "An area can have only one prefix row",
  "有模板在用这个类型，请先修改模板": "Update the templates that use this device type first",
  "设备不在清单里，请先在设备清单登记": "The device is not in the register. Register it first.",
  "设备名不能为空": "Enter a device name",
  "设备名和已有设备重复": "That device name is already in use",
  "端口配置": "Port configuration",
  "类型": "Type",
  "区域": "Area",
  "行": "Row",
  "编辑 · 设备清单": "Edit device",
  "新增 · 连接表": "Add connection",
  "编辑 · 连接表": "Edit connection"
},
  '全厂网络连线台账': 'Plant Network Cabling Register', '正在载入台账数据…': 'Loading register…',
  '撤销': 'Undo', '重做': 'Redo', '撤销 (Ctrl+Z)': 'Undo (Ctrl+Z)', '重做 (Ctrl+Y)': 'Redo (Ctrl+Y)', '已保存': 'Saved', '有未保存的修改': 'Unsaved changes',
  '保存': 'Save', '保存中…': 'Saving…', '保存到本页面 (Ctrl+S)': 'Save to this page (Ctrl+S)', '保存到本地 HTML 文件 (Ctrl+S)': 'Save to the local HTML file (Ctrl+S)',
  '导入 xlsx': 'Import xlsx', '导出 xlsx': 'Export xlsx', '下载 HTML': 'Download HTML', '另存为…': 'Save as…', '正在生成…': 'Generating…',
  '下载一个带全部数据的 HTML 文件，可离线打开和编辑': 'Download an HTML file with all data; opens and edits offline', '把当前数据另存成一个新的 HTML 文件': 'Save the current data as a new HTML file',
  '总览': 'Overview', '设备清单': 'Devices', '连接表': 'Connections', '待核对清单': 'Field checks', '光缆去向': 'Fibre routes', '区域图': 'Area diagram', '总图': 'Site map', '设置': 'Settings',
  '关闭': 'Close', '确定': 'OK', '取消': 'Cancel', '删除': 'Delete', '替换': 'Replace', '添加': 'Add', '保存这一行': 'Save row',
  '搜索（空格分隔多个词）': 'Search (separate words with spaces)', '搜索': 'Search', '清除筛选': 'Clear filters', '＋ 新增一行': '＋ Add row', '全部': 'All', '筛选': 'Filter',
  '点击排序': 'Click to sort', '自动计算，不能编辑': 'Calculated, not editable', '行操作': 'Row actions', '没有符合条件的行': 'No matching rows',
  '查看设备与前面板': 'Show device and front panel', '查看设备': 'Show device', '查看设备 / 前面板': 'Show device / front panel',
  '新增一条从此设备出发的连线': 'Add a connection from this device', '追线（从 A 端）': 'Trace (from end A)', '追线（从 B 端）': 'Trace (from end B)', '在区域图中查看': 'Show in area diagram',
  '用表单编辑这一行': 'Edit this row in a form', '复制为新行': 'Duplicate as new row', '在下方插入空行': 'Insert empty row below', '删除这一行': 'Delete this row',
  '可以用“撤销”恢复。': 'You can bring it back with Undo.',
  // column headers
  '设备名': 'Device', '别名': 'Alias', '类型': 'Type', '区域': 'Area', '柜号': 'Cabinet', 'U位': 'U pos.', '端口配置': 'Ports', '连接数': 'Links', '备注': 'Remarks',
  '线缆重新编号': 'Renumber cables', '线缆编号规则': 'Cable numbering rules', '原编号': 'Old no.', '线缆编号': 'Cable ID', 'A端设备': 'End A device', 'A端端口': 'End A port', 'B端设备': 'End B device', 'B端端口': 'End B port', '线缆类型': 'Cable type', '状态': 'Status', '检查': 'Check', '来源': 'Source',
  '序号': 'No.', '类别': 'Category', '位置': 'Location', '现在的记录 / 问题': 'Current record / issue', '图表里的处理': 'How it is drawn', '现场核对结果': 'Field check result', '核对日期': 'Check date',
  '层级': 'Level', '起点': 'From', '光缆 / 芯数': 'Cable / cores', '终点': 'To', '终点对应本表区域': 'To (area in this register)', '说明': 'Notes',
  '项目': 'Item', '选择': 'Choice', '线缆': 'Cable',
  // filters
  '（无柜号/终端）': '(no cabinet / terminal)', '重名': 'Duplicate name', '没有连线': 'No connections', '有端口备注': 'Port remarks', '有问题': 'Problems', '含“未记录”端口': 'Port “not recorded”',
  '跨区域': 'Cross-area', '未核对': 'Not checked', '已核对': 'Checked',
  // check results
  '两端信息不全': 'Ends incomplete', 'A端设备不在清单': 'End A device not listed', 'B端设备不在清单': 'End B device not listed', 'A端端口重复': 'End A port used twice', 'B端端口重复': 'End B port used twice', '编号重复': 'Duplicate cable ID',
  // overview
  '设备': 'Devices', '连线': 'Connections', '检查有问题': 'Check problems', '待核实连线': 'Connections to verify', '端口未记录': 'Ports not recorded', '点开处理': 'Open to fix', '全部 OK': 'All OK',
  '现场确认后改成“已核实”': 'Change to “Verified” after checking on site', '知道对端端口后补上': 'Fill in once the far port is known', '各区域': 'Areas', '柜': 'Cabinets',
  '一条跨区域连线会同时计入两端所在的区域。': 'A cross-area connection counts for both areas.', '检查有问题的连线': 'Connections with check problems', '编号': 'ID', 'A端': 'End A', 'B端': 'End B', '问题': 'Problem',
  '待核实的连线': 'Connections to verify', '没有': 'None', '点一行可追线；改状态请到连接表里点“状态”单元格。': 'Click a row to trace it; change the status in the Connections sheet.',
  // drawer / trace
  '编辑设备': 'Edit device', '＋ 新增连线': '＋ Add connection', '在连接表中筛选': 'Filter connections', '前面板（点端口追线）': 'Front panel (click a port to trace)', '端口与对端': 'Ports and far ends',
  '端口': 'Port', '对端': 'Far end', '空闲': 'Free', '没有连线': 'No connections', '设备名重复': 'Duplicate device name', '未分类': 'Unclassified', '（现场设备 / 终端）': '(field device / terminal)',
  '光纤': 'Fibre', '网线': 'Ethernet', '待核实': 'To verify', '双框 = 同一口两条（ODF 前后）': 'Double frame = two connections on one port (ODF front/rear)', '底部红线 = 备注里有端口问题': 'Red underline = port issue in remarks',
  '数字口': 'Numbered', '其他口': 'Other', '不在设备清单': 'Not in device list', '这个端口没有登记连线。': 'No connection recorded on this port.', '分支': 'Branch', '返回设备': 'Back to device',
  '经过 ODF 时按同一端口的前后两条继续追；经过收发器、视频光端机时继续到它的另一侧。': 'At an ODF the trace continues through the same port front/rear; through transceivers it continues to the other side.',
  '没有登记端口。在“端口配置”里写上端口（例如 01–24口），或在连接表里给它登记连线。': 'No ports recorded. Enter ports under “Ports” (e.g. 01–24口) or add connections for it.',
  // area diagram / map
  '前面板端口': 'Front-panel ports', '空闲端口': 'Free ports', '光纤/网线分色': 'Colour fibre/Ethernet', '跨区域去向': 'Cross-area destinations', '导出 SVG': 'Export SVG',
  '导出 CAD 图纸': 'Export CAD drawings', '生成全部区域 + 总图的 CAD 图纸（DXF），风格同参考图': 'Generate CAD drawings (DXF) of all areas + overview in the reference style',
  '图纸语言': 'Drawing language', '中英双语': 'Chinese + English', '中文': 'Chinese', '放大': 'Zoom in', '缩小': 'Zoom out', '适应窗口': 'Fit',
  '端口级跨区连线': 'Port-level cross-area links', '光缆总图（区域级）': 'Fibre master plan (area level)', '配线架级去向': 'Patch panel destinations', '皮带系统': 'Belt system',
  '端口级（条数）': 'Port level (count)', '光缆': 'Cable', '重新排布': 'Re-layout', '保存布局': 'Save layout', '把当前节点位置存进台账，下次打开保持不变': 'Store the node positions in the register',
  '光缆总图中的地点（不在本台账的区域里）': 'Site from the fibre master plan (not an area of this register)', '图形库加载失败，刷新页面再试。': 'The chart library failed to load; reload the page.',
  '布局已记下，保存后生效': 'Layout noted; save to keep it',
  // forms
  'A 端': 'End A', 'B 端': 'End B', '其他': 'Other', '设备不在清单里，请先在设备清单登记': 'Device not in the list; add it to Devices first', '设备名不能为空': 'Device name is required', '设备名和已有设备重复': 'Device name already exists',
  '（ODF 同一端口可登记两次：前面板跳线 + 后面光缆）': ' (an ODF port may be used twice: front patch + rear cable)',
  '写法：01–24口；光口1–4；X1P1、X2P1（“–”表示范围，“；”分组）': 'Format: 01–24口; 光口1–4; X1P1, X2P1 (“–” = range, “;” separates groups)',
  // settings
  '下拉选项': 'Drop-down lists', '每行一个选项。导出时会写回“下拉选项”工作表，并自动扩大 Excel 里的下拉范围。': 'One option per line. Written back to the “下拉选项” sheet on export; Excel drop-down ranges grow automatically.',
  '应用下拉选项': 'Apply lists', '绘图要求': 'Drawing requirements', '区域图默认按这里的选择显示；导出时写回“绘图要求”工作表。': 'The area diagram uses these choices; written back to the “绘图要求” sheet on export.',
  '应用绘图要求': 'Apply requirements', '总图地名对照': 'Site-map name aliases', '应用': 'Apply',
  '光缆总图里的地名写法和本表区域不一致时，在这里对照。每行：区域 = 别名1, 别名2。只保存在本页面，不写进 xlsx。': 'Map place names used in the fibre plan to areas. One line each: area = alias1, alias2. Kept in this page only, not in the xlsx.',
  '术语对照（中文 = English）': 'Glossary (Chinese = English)', '英文界面和 CAD 英文/双语图纸都用这张表翻译区域、设备类型、地名等词语。每行：中文 = English。': 'Used by the English interface and the English / bilingual CAD drawings to translate areas, device types, place names and other terms. One line each: Chinese = English.',
  '保存与导出': 'Saving and export',
  // banner / misc
  '恢复这些修改': 'Restore these changes', '丢弃': 'Discard', '用导入的表替换当前数据': 'Replace current data with the imported workbook', '本地文件 · ': 'Local file · ',
  '已导入，记得点“保存”': 'Imported; remember to Save', '这个视图不能保存': 'This view cannot save', '正在连接保存功能…': 'Connecting to saving…',
  '已同步更新': 'Updated', '是': 'Yes', '否': 'No', '检查问题': 'Check problems', '设备类型': 'Device types', '是/否': 'Yes/No',
  '光口': 'Optical', '电口': 'Electrical', '光': 'optical', '电': 'electrical', '上': 'top', '下': 'bottom', '光口1': 'Optical 1', '光口2': 'Optical 2', '电口1': 'Electrical 1', '电口2': 'Electrical 2',
  '这里是本地预览，不能保存到页面；可以导出 xlsx。': 'Local preview: cannot save to the page; you can export xlsx.',
  '这个视图不能保存，修改只保存在本浏览器草稿里；可以导出 xlsx。': 'This view cannot save; changes stay as a draft in this browser; you can export xlsx.',
  '你在这个页面上只有查看权限，修改只能导出成 xlsx。': 'You can only view this page; export changes as xlsx.', '保存功能不可用': 'Saving is unavailable',
  '本次要画的范围': 'Scope to draw', '输出格式': 'Output format', '参考图文件名': 'Reference drawing file', '设备画成前面板端口排列': 'Draw devices as front-panel port rows',
  '画出空闲端口': 'Draw free ports', '光纤与网线区分颜色/线型': 'Distinguish fibre / Ethernet by colour and linetype', '标注线缆编号': 'Label cable IDs',
  '“待核实”用红色虚线': '“To verify” as red dashed line', '跨区域连线画断点并标去向': 'Break cross-area lines and label the destination', '其他要求': 'Other requirements',
  '例如：二车间-磨矿配电室；或“总图”': 'e.g. 二车间-磨矿配电室, or “总图”', '参考图请转成 DXF 一起发': 'Convert the reference drawing to DXF',
  '每台设备画一排端口方框并标端口号': 'A row of numbered port boxes per device', '空闲端口用灰色显示，方便以后扩容': 'Free ports in grey, for future expansion', '标注“至 XX区域 XX设备 XX口”': 'Label “to <area> <device> <port>”',
  '切换到中文界面': 'Switch to Chinese', '给 AI 的说明': 'Notes for AI', '复制说明': 'Copy notes', '查看说明': 'View notes',
  '文件里附了一份说明，写清了用途、数据位置、各字段含义和规则。把这个 HTML 交给 AI 时，它能据此读懂并修改数据；也可以复制下来单独发给 AI。': 'The file carries notes on its purpose, where the data is, what each field means and the rules, so an AI given this HTML can read and edit the data. You can also copy the notes and send them to an AI separately.',
  // drop-down lists and the 词库 page
  '词库': 'Lists & terms', '核对类别': 'Check categories', '图表处理': 'How it is drawn', '光缆层级': 'Route levels', '去向状态': 'Route status',
  '＋ 新增选项…': '＋ New option…', '新增下拉选项': 'New drop-down option', '列表': 'List', '新选项（中文）': 'New option (Chinese)', '新术语（中文）': 'New term (Chinese)',
  '中文空着时直接用英文作为选项。也可以在“词库”页里改。': 'Leave Chinese empty to use the English text as the option. You can also edit lists on the “Lists & terms” page.',
  '请填写选项': 'Enter the option', '这个选项已经有了': 'This option already exists', '选项里不能有“=”': 'An option cannot contain “=”', '中文里不能有“=”': 'The Chinese cannot contain “=”', '中文和英文都要填': 'Fill in both Chinese and English',
  '表格里的下拉框也可以直接选“＋ 新增选项…”。': 'In the sheets you can also pick “＋ New option…” in a drop-down.', '在用': 'In use', '用于': 'Used in', '上移': 'Move up', '下移': 'Move down', '固定': 'fixed',
  '在表里查看': 'Show in the sheet', '程序按这个名字判断，中文不能改': 'The program relies on this name; the Chinese cannot be changed', '删除选项': 'Delete option',
  '改中文会同步改掉表里所有用到它的单元格。英文空着时自动翻译（灰字为自动译名）。': 'Changing the Chinese also changes every cell that uses it. Empty English = automatic translation (shown in grey).',
  '标“固定”的选项程序要用来判断（画图、检查），中文不能改、不能删，英文可以改。': 'Options marked “fixed” are used by the program (drawings, checks): their Chinese cannot be changed or deleted; the English can.',
  '以“区域级”“配线架级”“设备级”开头的层级才会画进总图。': 'Only levels starting with “区域级”, “配线架级” or “设备级” are drawn on the site map.',
  '搜索术语': 'Search terms', '按文本编辑…': 'Edit as text…', '按文本编辑术语对照': 'Edit the glossary as text', '每行：中文 = English': 'One per line: Chinese = English',
  '英文界面、英文 xlsx 和 CAD 英文图纸都用这张表翻译。名称会按词逐段替换，长词优先。': 'Used by the English interface, the English xlsx and English CAD drawings. Names are translated term by term, longest terms first.',
  '下拉选项与术语对照': 'Drop-down lists and glossary', '打开词库': 'Open Lists & terms',
  '已移到“词库”页：可以逐条新增、改名（表里同步改）、删除，并填写英文。': 'Now on the “Lists & terms” page: add, rename (cells follow), delete and give each one an English name.',
  '现场设备 / 终端': 'Field devices / terminals', '无编号': 'no ID', '追线': 'Trace',
  '不在下拉列表中，确认要手填吗？': 'Not in the drop-down list. Type it anyway?', '该设备不在设备清单里，请先到设备清单登记。': 'This device is not in the device list; add it there first.',
};
const UI_PAT = [
  [/^(\d+) \/ (\d+) 行$/, '$1 / $2 rows'],
  [/^上次保存 (.+)$/, 'Last saved $1'], [/^本地文件 · 上次保存 (.+)$/, 'Local file · last saved $1'],
  [/^柜内 (\d+) 台 · 终端\/去向 (\d+) 个$/, '$1 in cabinets · $2 terminals'], [/^光纤 (\d+) · 网线 (\d+)$/, 'Fibre $1 · Ethernet $2'],
  [/^共 (\d+) 项，未填核对结果$/, '$1 items, no result yet'], [/^设备清单里有 (\d+) 行设备名重复$/, '$1 device rows have duplicate names'],
  [/^(\d+) 台设备 · (\d+) 条区域内连线$/, '$1 devices · $2 connections inside the area'], [/^(\d+) 条$/, '$1'],
  [/^端口 (\d+)\/(\d+) 在用$/, 'ports $1/$2 in use'], [/^检查：(.+)$/, m => 'Check: ' + trUI(m[1])],
  [/^已同步更新 (\d+) 处引用了旧设备名的单元格$/, 'Updated $1 cells that used the old device name'],
  [/^(新增|编辑) · (.+)$/, m => (m[1] === '新增' ? 'Add · ' : 'Edit · ') + trUI(m[2])], [/^追线 · (.+)$/, 'Trace · $1'],
  [/^最近修改：(.+)$/, m => 'Last change: ' + trUI(m[1])], [/^撤销：(.+)$/, m => 'Undo: ' + trUI(m[1])], [/^重做：(.+)$/, m => 'Redo: ' + trUI(m[1])],
  [/^分支 (\d+)$/, 'Branch $1'], [/^备注：(.+)$/, 'Remarks: $1'],
  [/^(→ .+?)（([^，（]*)，([^，）]+)）$/, m => `${m[1]} (${m[2] || 'no ID'}, ${trUI(m[3])})`], [/^已生成 (\d+) 张图，(\d+) 个跳转视图$/, 'Generated $1 sheets, $2 named views'],
];
function trUI(s) {
  if (!s) return s;
  if (s.includes('\n')) return s.split('\n').map(trUI).join('\n');
  const core = s.trim(); if (!core || !HAS_CJK.test(core)) return s;
  let out = LANG === 'sr' ? UI_SR[core] ?? UI_EN[core] : UI_EN[core];
  if (out === undefined) for (const [re, rep] of LANG === 'sr' ? UI_PAT_SR : UI_PAT) { const m = core.match(re); if (m) { out = typeof rep === 'function' ? rep(m) : core.replace(re, rep); break; } }
  if (out === undefined && core.startsWith('· ')) { const lead = s.match(/^\s*/)[0]; return lead + '· ' + trUI(core.slice(2)); }
  if (out === undefined && core.includes(' · ')) { const lead = s.match(/^\s*/)[0]; return lead + core.split(' · ').map(p => p ? trUI(p) : p).join(' · '); }
  if (out === undefined) { const g = glossary().map.get(core); if (g) out = g; else { const a = core.match(/^(一车间|二车间)-(.+)$/); if (a) { const e = enName(core); if (e.full) out = e.text; } } }
  if (out === undefined) return s;
  const lead = s.match(/^\s*/)[0], trail = s.match(/\s*$/)[0];
  return lead + out + trail;
}

/* ===== table values in English / Serbian mode (“English” below stands for either) =====
   The register keeps its values in Chinese (the program logic, the xlsx formulas and the CAD export read them).
   In English mode the columns listed here are shown in English, and “导出 xlsx” writes them in English:
   'term' = the whole value is looked up in the glossary (drop-down lists, categories);
   'name' = names / positions / sources are translated piece by piece with the glossary (enName).
   A value is shown in English only when it translates completely and no other value already uses that
   English text; otherwise it stays Chinese, so two different devices never look the same. */
const I18N_COLS = {
  devices: { '设备名': 'name', '别名': 'name', '类型': 'term', '区域': 'term', '柜号': 'name' },
  links: { 'A端设备': 'name', 'A端端口': 'name', 'B端设备': 'name', 'B端端口': 'name', '线缆类型': 'term', '状态': 'term', '来源': 'name' },
  checks: { '区域': 'term', '类别': 'term', '位置': 'name', '图表里的处理': 'term', '备注': 'term' },
  ips: { '对应设备': 'name', '用途 / 名称': 'name', '区域': 'term', '位置': 'name', '状态': 'term' },
  routes: { '层级': 'term', '起点': 'name', '光缆 / 芯数': 'name', '终点': 'name', '终点对应本表区域': 'term', '状态': 'term', '来源': 'name' },
};
const i18nMode = (sheet, col) => (I18N_COLS[sheet] && I18N_COLS[sheet][col]) || '';
// states of the IP table: a register with its own glossary does not have them yet
const FIXED_TERMS = { en: { '在用': 'In use', '空闲': 'Free', '预留': 'Reserved' }, sr: { '在用': 'U upotrebi', '空闲': 'Slobodno', '预留': 'Rezervisano' } };
const DATA_PAT = [
  [/第(\d+)行/g, ' row $1 '], [/第(\d+)/g, ' row $1 '], [/(\d+)行/g, 'row $1'], [/(\d+)芯/g, '$1-core '], [/？芯/g, '?-core '],
  [/[(（]新[)）]/g, ' (new) '], [/([A-Za-z0-9])进$/, '$1 in'], [/([A-Za-z0-9])出$/, '$1 out'], [/？/g, '?'],
  [/负(\d+)/g, ' -$1 level '], [/(\d+)水平/g, ' $1 level '], [/(^|[^A-Za-z])([A-Z])区/g, '$1 Zone $2 '], [/(\d+)号带/g, ' No.$1 belt '], [/^新(?=[一-鿿])/, 'New '], [/(\d+)箱/g, ' Box $1 '],
];
function trDataRaw(s, mode, lang = glossLang()) {
  s = str(s); if (!s || !HAS_CJK.test(s)) return s;
  const g = glossary(lang).map.get(s.trim()) || (mode === 'term' && (FIXED_TERMS[lang] || {})[s.trim()]); if (g) return g;
  let t = s; if (mode === 'name') for (const [re, rep] of lang === 'sr' ? DATA_PAT_SR : DATA_PAT) t = t.replace(re, rep);
  const e = enName(t.trim(), false, lang); return e.full ? e.text : s;
}
let DT = null;
function dataTr() {
  if (DT) return DT;
  const res = new Map(), byEn = new Map(), seen = new Set();
  const claim = (en, zh) => { const k = lc(en); let s = byEn.get(k); if (!s) byEn.set(k, s = new Set()); s.add(zh); };
  const visit = (v, mode) => {
    v = str(v); if (!v) return;
    const key = mode + '\u0001' + v; if (seen.has(key)) return; seen.add(key);
    if (!HAS_CJK.test(v)) { claim(v, v); return; }
    const en = trDataRaw(v, mode); if (en === v) return;
    res.set(key, en); claim(en, v);
  };
  for (const k of SHEET_KEYS) for (const c of cols(k)) { const m = i18nMode(k, c); if (m) for (const r of rows(k)) visit(r[c], m); }
  for (const vals of Object.values(S.state.options || {})) for (const v of vals || []) visit(v, 'term');
  for (const [key, en] of res) if (byEn.get(lc(en)).size > 1) res.delete(key);
  return (DT = { res, seen });
}
// English for a stored value (whatever the interface language); the value itself when there is none
function dataEn(v, mode) {
  if (!mode) return v;
  const s = str(v); if (!s || !HAS_CJK.test(s)) return v;
  const D = dataTr(), key = mode + '\u0001' + s, t = D.res.get(key);
  return t !== undefined ? t : D.seen.has(key) ? v : trDataRaw(s, mode);
}
// what a cell shows in the current interface language
const disp = (sheet, col, v) => LANG !== 'zh' ? dataEn(v, i18nMode(sheet, col)) : v;
// a name / port / place in the current language (drawings, drawer, site map)
const nmEn = v => LANG !== 'zh' ? str(dataEn(v, 'name')) : str(v);
// short port label inside a port box (4 characters at most)
function portLbl(p) {
  let t = str(p); if (LANG === 'zh' || !HAS_CJK.test(t)) return t;
  t = t.replace(/光口/g, 'Opt').replace(/电口/g, 'RJ');
  if (HAS_CJK.test(t)) { const e = nmEn(p); if (!HAS_CJK.test(e)) t = e; }
  return t;
}
// English shown in an editor → the stored Chinese value
function dataZh(v, mode) {
  const D = dataTr();
  if (!D.back) { D.back = new Map(); for (const [k, en] of D.res) { const i = k.indexOf('\u0001'); D.back.set(k.slice(0, i) + '\u0001' + en, k.slice(i + 1)); } }
  const z = D.back.get(mode + '\u0001' + v); return z !== undefined ? z : v;
}
// value typed in an editor that showed disp(orig): unchanged → orig; an English name → its Chinese; otherwise as typed
function editBack(sheet, col, typed, orig, row) {
  const m = LANG !== 'zh' ? i18nMode(sheet, col) : ''; if (!m || typeof typed !== 'string') return typed;
  const t = typed.replace(/\s+$/, '');
  if (t === str(disp(sheet, col, orig)).replace(/\s+$/, '')) return orig;
  if (spec(sheet, col).combo) for (const o of optionList(sheet, col, row)) if (str(dataEn(o, m)) === t) return o;
  return dataZh(t, m);
}
const T = s => LANG !== 'zh' ? trUI(s) : s;

const I18N_ORIG = new WeakMap();
const I18N_ATTRS = ['title', 'placeholder', 'aria-label'];
function i18nNode(root) {
  if (LANG === 'zh' || !root) return;
  if (root.nodeType === 3) { i18nText(root); return; }
  if (root.nodeType !== 1) return;
  if (root.closest && root.closest('script,style,textarea')) return;
  // text inside [data-raw] is typed data and stays as it is; titles on buttons in there are still translated
  const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT, { acceptNode: n => n.nodeType === 1 && /^(SCRIPT|STYLE|TEXTAREA)$/.test(n.tagName) ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT });
  i18nAttrs(root);
  const rawRoot = !!(root.closest && root.closest('[data-raw]'));
  for (let n = w.nextNode(); n; n = w.nextNode()) {
    if (n.nodeType === 3) { if (!rawRoot && !(n.parentElement && n.parentElement.closest('[data-raw]'))) i18nText(n); }
    else i18nAttrs(n);
  }
}
function i18nText(n) {
  const v = n.nodeValue; if (!v || !HAS_CJK.test(v)) return;
  if (n.parentElement && n.parentElement.closest('[data-raw]')) return;
  const t = trUI(v); if (t !== v) { if (!I18N_ORIG.has(n)) I18N_ORIG.set(n, v); n.nodeValue = t; }
}
function i18nAttrs(el) {
  for (const a of I18N_ATTRS) {
    const v = el.getAttribute && el.getAttribute(a); if (!v || !HAS_CJK.test(v)) continue;
    const t = trUI(v); if (t !== v) { if (!el.hasAttribute('data-zh-' + a)) el.setAttribute('data-zh-' + a, v); el.setAttribute(a, t); }
  }
}
function i18nRestore() {
  const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT);
  for (let n = w.currentNode; n; n = w.nextNode()) {
    if (n.nodeType === 3 && I18N_ORIG.has(n)) { n.nodeValue = I18N_ORIG.get(n); I18N_ORIG.delete(n); }
    else if (n.nodeType === 1) for (const a of I18N_ATTRS) { const z = n.getAttribute('data-zh-' + a); if (z != null) { n.setAttribute(a, z); n.removeAttribute('data-zh-' + a); } }
  }
}
let i18nObserver = null;
function i18nStart() {
  if (i18nObserver) return;
  i18nObserver = new MutationObserver(muts => {
    if (LANG === 'zh') return;
    for (const m of muts) {
      if (m.type === 'childList') m.addedNodes.forEach(i18nNode);
      else if (m.type === 'characterData') i18nText(m.target);
      else if (m.type === 'attributes') i18nAttrs(m.target);
    }
  });
  i18nObserver.observe(document.body, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: I18N_ATTRS });
}
function setLang(l) {
  i18nRestore();
  LANG = isViewLanguage(l) ? l : 'zh';
  DT = null;
  document.documentElement.lang = { zh: 'zh-CN', en: 'en', sr: 'sr-Latn' }[LANG];
  document.title = T('全厂网络连线台账');
  const next = VIEW_LANGS[(VIEW_LANGS.indexOf(LANG) + 1) % VIEW_LANGS.length], b = document.getElementById('btnLang');
  if (b) { b.textContent = { zh: '中文', en: 'EN', sr: 'SR' }[next]; b.setAttribute('data-raw', '1'); b.title = languageName(next); }
  if (LANG !== 'zh') i18nNode(document.body);
}
