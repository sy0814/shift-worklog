'use strict';
/* ===== Serbian (Latin script) =====
   Same scheme as English in i18n.js: UI_SR = fixed phrases, UI_PAT_SR = phrases with numbers, DEFAULT_GLOSSARY_SR = terms
   used to translate names / places / types, CAD_SR = fixed phrases on the DXF drawings.
   A phrase missing here falls back to English. Loaded after i18n.js. */

// phrases added for the work-record system and messages that had no English before
Object.assign(UI_EN, {
  '导入台账 HTML': 'Import register HTML', '导入以前单独使用的 HTML 台账文件，替换当前数据': 'Import a register HTML file used before; it replaces the current data',
  '还没有台账数据。请导入以前单独使用的 HTML 台账文件，或直接新增设备。': 'The register is empty. Import the HTML register file used before, or add devices directly.',
  '还没有台账数据，请联系管理员导入。': 'The register is empty. Ask an administrator to import it.',
  '这个文件里没有台账数据，不能导入。请选择网络连线台账的 HTML 文件。': 'This file contains no register data. Choose the HTML file of the network cabling register.',
  '用导入的文件替换当前数据': 'Replace current data with the imported file', '可以用“撤销”退回。': 'You can bring it back with Undo.',
  '你只有查看权限，不能修改。': 'You can only view the register, not change it.', '只读': 'Read only',
  '已保存，大家打开都能看到。': 'Saved. Everyone sees the changes now.', '保存到服务器 (Ctrl+S)': 'Save to the server (Ctrl+S)',
  '有人刚保存了新版本，你的修改没有覆盖它。': 'Someone saved a newer version; your changes did not overwrite it.', '重新载入': 'Reload',
  '重新载入后，你的修改会作为草稿保留，可以选择恢复。': 'After reloading, your changes are kept as a draft you can restore.',
  '登录已过期，请重新登录后再保存。': 'Your login has expired. Log in again, then save.', '网络不通，修改仍在页面上，请稍后再保存。': 'No connection. Your changes are still on the page; save again later.',
  '历史版本': 'Version history', '版本': 'Version', '保存人': 'Saved by', '恢复这个版本': 'Restore this version', '当前': 'Current', '还没有保存记录': 'Nothing saved yet',
  '服务器保留最近 100 个版本。恢复后要点“保存”才生效。': 'The server keeps the last 100 versions. A restored version takes effect after you save.',
  '把这个版本的数据放回来？': 'Bring back the data of this version?', '已放回，记得点“保存”': 'Brought back; remember to Save', '恢复版本': 'Restore version', '读取失败': 'Could not load',
  '译文语言': 'Translation language', '中文（原文）': 'Chinese (original)', '塞尔维亚语': 'Serbian',
  '中英双语 ': 'Chinese + English', '中塞双语': 'Chinese + Serbian',
  '已移到“词库”页：可以逐条新增、改名（表里同步改）、删除，并填写英文和塞语。': 'Now on the “Lists & terms” page: add, rename (cells follow), delete and give each one an English and Serbian name.',
  '译文空着时自动翻译（灰字为自动译名）。改中文会同步改掉表里所有用到它的单元格。': 'Empty translation = automatic translation (shown in grey). Changing the Chinese also changes every cell that uses it.',
  '外文界面、外文 xlsx 和 CAD 图纸都用这张表翻译。名称会按词逐段替换，长词优先。': 'Used by the foreign-language interface, xlsx and CAD drawings. Names are translated term by term, longest terms first.',
  '标“固定”的选项程序要用来判断（画图、检查），中文不能改、不能删，译文可以改。': 'Options marked “fixed” are used by the program (drawings, checks): their Chinese cannot be changed or deleted; the translation can.',
  '术语对照': 'Glossary', '每行：中文 = 译文': 'One per line: Chinese = translation', '中文和译文都要填': 'Fill in both the Chinese and the translation',
  '按表单编辑': 'Edit in a form', '条': '', '新选项的译文': 'Translation', '修改': 'Edited', '新增': 'Added',
  '设备不在清单里：': 'Device not in the list: ', '导出失败：': 'Export failed: ', '导入失败：': 'Import failed: ', '保存失败：': 'Save failed: ', '生成 HTML 失败：': 'Could not create the HTML file: ',
  '下载没有完成：': 'Download not finished: ', '。修改仍在页面上，请稍后再试。': '. Your changes are still on the page; try again later.', '恢复草稿': 'Restore draft',
  '数据太大，保存不了。': 'The data is too large to save.', '调整下拉选项顺序': 'Reorder options', '取消选择': 'Clear selection', '编辑': 'Edit', '配线架': 'Patch panel', '机柜': 'Cabinet',
  '在线分析仪': 'Online Analyser', '方向': 'Direction', '叠层方向待确认': 'Upper / lower panel to confirm',
  '当前数据': 'Current data', '通过 AI': 'via AI',
});

const UI_SR = {
  // file / save (offline HTML)
  '请选择当前打开的原文件': 'Izaberite originalni HTML fajl koji je otvoren', '浏览器尚未授权写回此文件': 'Pregledač nema dozvolu da upiše u ovaj fajl',
  '原文件内容已变化，请重新打开后再保存，或使用另存为。': 'Originalni fajl je izmenjen. Otvorite ga ponovo pre čuvanja ili koristite „Sačuvaj kao”.', '已保存到原文件': 'Sačuvano u originalni fajl', '副本已保存': 'Kopija je sačuvana',
  // bulk delete
  '删除选中的设备': 'Obriši izabrane uređaje', '所选设备将从设备清单移除。连接表保留，引用缺失设备的连线会标记对应端设备不在清单。': 'Izabrani uređaji se uklanjaju iz spiska. Veze ostaju, a kraj bez uređaja biće označen.',
  '删除选中的连线': 'Obriši izabrane veze', '删除选中的待核对记录': 'Obriši izabrane stavke za proveru', '连线记录': 'veze', '待核对记录': 'stavke za proveru', '光缆去向': 'Trase optike',
  '选择连线': 'Izaberi vezu', '选择待核对记录': 'Izaberi stavku za proveru', '由设备端口配置定义的端口在断开后会显示为空闲。': 'Portovi iz konfiguracije uređaja posle brisanja veze prikazuju se kao slobodni.',
  '这次只删除所选的核对事项。': 'Brišu se samo izabrane stavke za proveru.', '如有对应的连接表记录，出图仍会使用该连线。': 'Ako postoji odgovarajuća veza u tabeli veza, crtež je i dalje koristi.',
  '编辑光缆去向': 'Izmeni trase optike', '删除选中的光缆去向': 'Obriši izabrane trase', '选择光缆去向': 'Izaberi trasu', '删除后可用一次撤销恢复。': 'Jednim „Poništi” sve se vraća.', '行号': 'Red', '记录已变更，请重新选择': 'Podaci su izmenjeni. Izaberite ponovo.',
  // language
  '语言设置': 'Jezik', '本机界面语言': 'Jezik u ovom pregledaču', '文件默认语言': 'Podrazumevani jezik fajla', '跟随台账默认语言': 'Prati podrazumevani jezik evidencije', '应用文件默认语言': 'Primeni podrazumevani jezik',
  '顶部语言按钮也只调整当前浏览器的显示。': 'Dugme za jezik na vrhu takođe menja prikaz samo u ovom pregledaču.', '首次打开台账时使用此语言。修改后请保存 HTML。': 'Jezik pri prvom otvaranju evidencije. Posle izmene sačuvajte HTML.',
  // templates
  '批量应用模板': 'Primeni šablone na više uređaja', '取消设备选择': 'Poništi izbor', '取消选择': 'Poništi izbor', '选择设备': 'Izaberi uređaj', '选择当前筛选结果': 'Izaberi sve filtrirane', '设备记录已变更': 'Podaci o uređaju su izmenjeni', '请选择这一类型的模板': 'Izaberite šablon za ovaj tip uređaja',
  '这一类型暂无模板': 'Nema šablona za ovaj tip uređaja', '类型未填写': 'Tip nije upisan', '可以应用': 'Može se primeniti', '已是该模板': 'Već odgovara šablonu', '待选模板': 'Čeka izbor šablona', '需要确认': 'Potrebna potvrda', '有冲突': 'Konflikt', '模板匹配状态': 'Stanje šablona',
  '没有可以应用的设备或连线端口有冲突': 'Nema uređaja za primenu ili postoji konflikt portova', '保存记录': 'Istorija čuvanja', '首次保存后，改动摘要会显示在这里': 'Pregled izmena se pojavljuje posle prvog čuvanja', '发布保存': 'Objavljeno', '修改': 'Izmenjeno', '新增': 'Dodato',
  '行顺序变更': 'Promenjen redosled', '字段变更': 'Promenjene kolone', '套用模板规格的设备': 'Uređaji usklađeni sa šablonom', '连线端点变更': 'Promenjeni krajevi veza', 'Excel 导出格式': 'Format Excel izvoza', '无数据改动': 'Bez izmena podataka', '保存时间': 'Vreme čuvanja', '保存方式': 'Način čuvanja', '改动摘要': 'Pregled izmena',
  '总图布局': 'Raspored na mapi', '界面语言': 'Jezik prikaza', '下载已发起，打开下载的 HTML 可查看本次保存记录。': 'Preuzimanje je pokrenuto. Preuzeti HTML sadrži zapis o ovom čuvanju.',
  '应用设备模板…': 'Primeni šablon uređaja…', '模板缺少这些已接线端口': 'Šablon nema ove povezane portove', '应用后端口会冲突': 'Primena bi izazvala konflikt portova', '请选择已接线端口的对应位置': 'Izaberite odgovarajuće mesto za povezane portove', '设备规格须匹配现有模板': 'Uređaj mora odgovarati postojećem šablonu', '选择对应端口': 'Izaberi odgovarajući port',
  'OFD 和交换机的端口配置由设备模板填写': 'Portovi za OFD i svič upisuju se iz šablona', '将同步更新连线端点': 'Krajevi veza koji se menjaju', '设备备注、光缆去向、待核对清单里写的旧端口号不会自动改': 'Stari brojevi portova u napomenama, trasama i stavkama za proveru ne menjaju se automatski',
  '有设备仍需要这套模板，请先给它选择另一套模板': 'Ovaj šablon je još potreban nekom uređaju. Prvo mu dodelite drugi šablon.', '请为模板填写端口配置': 'Upišite portove za šablon',
  '设备模板': 'Šabloni uređaja', '区域前缀': 'Prefiksi zona', '选择模板': 'Izaberi šablon', '在下方插入设备': 'Umetni uređaj ispod', '＋ 新增柜号': '+ Dodaj ormar', '新增柜号': 'Dodaj ormar', '新柜号': 'Novi ormar', '无柜号（现场设备）': 'Bez ormara (uređaj na terenu)', '英文名称': 'Engleski naziv', '名称': 'Naziv', '简称': 'Skraćenica',
  '使用建议名称': 'Koristi predloženi naziv', '只有 IP 地址': 'Samo IP adresa', '端口预览': 'Pregled portova', '请先在词库中添加设备模板': 'Prvo dodajte šablon uređaja u rečniku', '请选择设备模板，缺少的模板请先在词库添加': 'Izaberite šablon uređaja. Ako ga nema, dodajte ga u rečniku.', '请选择区域': 'Izaberite zonu', '请选择词库中的设备类型': 'Izaberite tip uređaja iz rečnika',
  '请填写新柜号': 'Upišite oznaku novog ormara', '柜号不能包含斜杠': 'Oznaka ormara ne sme imati kosu crtu', '请输入有效的 IP 地址': 'Upišite ispravnu IP adresu', '请填写区域前缀，前缀不能包含斜杠': 'Upišite prefiks zone bez kose crte', '区域前缀不能包含斜杠': 'Prefiks zone ne sme imati kosu crtu', '请填写模板名称和简称': 'Upišite naziv i skraćenicu šablona', '简称不能包含斜杠': 'Skraćenica ne sme imati kosu crtu',
  '设备模板名称重复': 'Naziv šablona već postoji', '建议名称已存在，设备名保留': 'Predloženi naziv već postoji. Naziv uređaja nije menjan.', '同时更新设备名？': 'Promeniti i naziv uređaja?', '同时更新这些设备名？': 'Promeniti i nazive ovih uređaja?', '这些设备的建议名称已存在，保留原名': 'Predloženi nazivi već postoje. Zadržani su stari nazivi:', '请填写有效且未使用的柜号': 'Upišite ispravnu oznaku ormara koja nije u upotrebi',
  '来自设备清单': 'Iz spiska uređaja', '新增设备': 'Dodaj uređaj', '＋ 登记为新设备': '+ Evidentiraj kao nov uređaj', '登记': 'Evidentiraj', '编辑设备模板': 'Izmeni šablon uređaja', '新增设备模板': 'Dodaj šablon uređaja', '删除设备模板': 'Obriši šablon uređaja', '修改柜号': 'Preimenuj ormar', '删除柜号': 'Obriši ormar', '全部区域': 'Sve zone', '操作': 'Radnje', '匹配设备': 'Odgovara uređaja', '改名': 'Preimenuj',
  '工作表缺少必填列': 'U listu nedostaju obavezne kolone', '同一区域只能有一条前缀记录': 'Zona može imati samo jedan prefiks', '有模板在用这个类型，请先修改模板': 'Neki šablon koristi ovaj tip. Prvo izmenite šablon.', '设备不在清单里，请先在设备清单登记': 'Uređaj nije u spisku. Prvo ga dodajte.', '设备名不能为空': 'Upišite naziv uređaja', '设备名和已有设备重复': 'Taj naziv uređaja već postoji',
  '行': 'Red', '编辑 · 设备清单': 'Izmeni uređaj', '新增 · 连接表': 'Dodaj vezu', '编辑 · 连接表': 'Izmeni vezu',
  // top bar
  '全厂网络连线台账': 'Evidencija mreže fabrike', '正在载入台账数据…': 'Učitavanje evidencije…', '撤销': 'Poništi', '重做': 'Ponovi', '撤销 (Ctrl+Z)': 'Poništi (Ctrl+Z)', '重做 (Ctrl+Y)': 'Ponovi (Ctrl+Y)', '已保存': 'Sačuvano', '有未保存的修改': 'Nesačuvane izmene',
  '保存': 'Sačuvaj', '保存中…': 'Čuvanje…', '保存到本页面 (Ctrl+S)': 'Sačuvaj na ovoj stranici (Ctrl+S)', '保存到本地 HTML 文件 (Ctrl+S)': 'Sačuvaj u lokalni HTML fajl (Ctrl+S)', '导入 xlsx': 'Uvezi xlsx', '导出 xlsx': 'Izvezi xlsx', '下载 HTML': 'Preuzmi HTML', '另存为…': 'Sačuvaj kao…', '正在生成…': 'Pravi se…',
  '下载一个带全部数据的 HTML 文件，可离线打开和编辑': 'Preuzmi HTML fajl sa svim podacima; radi i bez mreže', '把当前数据另存成一个新的 HTML 文件': 'Sačuvaj trenutne podatke kao nov HTML fajl',
  '总览': 'Pregled', '设备清单': 'Uređaji', '连接表': 'Veze', '待核对清单': 'Stavke za proveru', '区域图': 'Šema zone', '总图': 'Mapa', '设置': 'Podešavanja', '关闭': 'Zatvori', '确定': 'U redu', '取消': 'Otkaži', '删除': 'Obriši', '替换': 'Zameni', '添加': 'Dodaj', '保存这一行': 'Sačuvaj red', '编辑': 'Izmeni',
  // tables
  '搜索（空格分隔多个词）': 'Pretraga (reči razdvojite razmakom)', '搜索': 'Pretraga', '清除筛选': 'Obriši filtere', '＋ 新增一行': '+ Dodaj red', '全部': 'Sve', '筛选': 'Filter', '点击排序': 'Klikni za sortiranje', '自动计算，不能编辑': 'Računa se automatski, ne menja se', '行操作': 'Radnje za red', '没有符合条件的行': 'Nema odgovarajućih redova',
  '查看设备与前面板': 'Prikaži uređaj i prednji panel', '查看设备': 'Prikaži uređaj', '查看设备 / 前面板': 'Prikaži uređaj / prednji panel', '新增一条从此设备出发的连线': 'Dodaj vezu od ovog uređaja', '追线（从 A 端）': 'Prati liniju (od kraja A)', '追线（从 B 端）': 'Prati liniju (od kraja B)', '在区域图中查看': 'Prikaži na šemi zone', '用表单编辑这一行': 'Izmeni red u formi', '复制为新行': 'Kopiraj kao nov red', '在下方插入空行': 'Umetni prazan red ispod', '删除这一行': 'Obriši ovaj red', '可以用“撤销”恢复。': 'Može se vratiti sa „Poništi”.',
  '设备名': 'Uređaj', '别名': 'Drugi naziv', '类型': 'Tip', '区域': 'Zona', '柜号': 'Ormar', 'U位': 'U poz.', '端口配置': 'Portovi', '连接数': 'Broj veza', '备注': 'Napomena',
  '线缆重新编号': 'Nova numeracija kablova', '线缆编号规则': 'Pravila numeracije kablova', '原编号': 'Stari broj', '线缆编号': 'Br. kabla', 'A端设备': 'Uređaj A', 'A端端口': 'Port A', 'B端设备': 'Uređaj B', 'B端端口': 'Port B', '线缆类型': 'Tip kabla', '状态': 'Status', '检查': 'Kontrola', '来源': 'Izvor',
  '序号': 'R. br.', '类别': 'Kategorija', '位置': 'Mesto', '现在的记录 / 问题': 'Trenutni zapis / problem', '图表里的处理': 'Prikaz na crtežu', '现场核对结果': 'Rezultat provere', '核对日期': 'Datum provere',
  '层级': 'Nivo', '起点': 'Od', '光缆 / 芯数': 'Kabl / vlakna', '终点': 'Do', '终点对应本表区域': 'Do (zona u evidenciji)', '说明': 'Opis', '项目': 'Stavka', '选择': 'Izbor', '线缆': 'Kabl',
  '（无柜号/终端）': '(bez ormara / krajnji uređaj)', '重名': 'Isti naziv', '没有连线': 'Bez veza', '有端口备注': 'Napomena o portu', '有问题': 'Problemi', '含“未记录”端口': 'Port „nije upisan”', '跨区域': 'Između zona', '未核对': 'Nije provereno', '已核对': 'Provereno',
  '两端信息不全': 'Nepotpuni krajevi', 'A端设备不在清单': 'Uređaj A nije u spisku', 'B端设备不在清单': 'Uređaj B nije u spisku', 'A端端口重复': 'Port A zauzet dvaput', 'B端端口重复': 'Port B zauzet dvaput', '编号重复': 'Isti broj kabla',
  // overview
  '设备': 'Uređaj', '连线': 'Veze', '检查有问题': 'Problemi pri kontroli', '待核实连线': 'Veze za proveru', '端口未记录': 'Port nije upisan', '点开处理': 'Otvori i reši', '全部 OK': 'Sve OK', '现场确认后改成“已核实”': 'Posle provere na terenu promenite u „Provereno”', '知道对端端口后补上': 'Dopunite kada se sazna port', '各区域': 'Zone', '柜': 'Ormari',
  '一条跨区域连线会同时计入两端所在的区域。': 'Veza između zona računa se u obe zone.', '检查有问题的连线': 'Veze sa problemima', '编号': 'Broj', 'A端': 'Kraj A', 'B端': 'Kraj B', '问题': 'Problem', '待核实的连线': 'Veze za proveru', '没有': 'Nema', '点一行可追线；改状态请到连接表里点“状态”单元格。': 'Klik na red prati liniju; status se menja u tabeli „Veze”.',
  // drawer
  '编辑设备': 'Izmeni uređaj', '＋ 新增连线': '+ Dodaj vezu', '在连接表中筛选': 'Filtriraj u vezama', '前面板（点端口追线）': 'Prednji panel (klik na port prati liniju)', '端口与对端': 'Portovi i drugi kraj', '端口': 'Port', '对端': 'Drugi kraj', '空闲': 'Slobodno', '设备名重复': 'Isti naziv uređaja', '未分类': 'Bez tipa', '（现场设备 / 终端）': '(uređaj na terenu)', '光纤': 'Optika', '网线': 'Mrežni kabl', '待核实': 'Za proveru',
  '双框 = 同一口两条（ODF 前后）': 'Dvostruki okvir = dve veze na portu (ODF napred/nazad)', '底部红线 = 备注里有端口问题': 'Crvena crta = problem u napomeni', '数字口': 'Numerisani', '其他口': 'Ostali', '不在设备清单': 'Nije u spisku uređaja', '这个端口没有登记连线。': 'Za ovaj port nema upisane veze.', '分支': 'Grana', '返回设备': 'Nazad na uređaj',
  '经过 ODF 时按同一端口的前后两条继续追；经过收发器、视频光端机时继续到它的另一侧。': 'Na ODF-u se praćenje nastavlja kroz isti port (napred/nazad); kroz konvertor nastavlja na drugu stranu.', '没有登记端口。在“端口配置”里写上端口（例如 01–24口），或在连接表里给它登记连线。': 'Nema upisanih portova. Upišite ih u „Portovi” (npr. 01–24口) ili dodajte veze.',
  // diagrams
  '前面板端口': 'Portovi na panelu', '空闲端口': 'Slobodni portovi', '光纤/网线分色': 'Boje optika/mrežni', '跨区域去向': 'Ka drugim zonama', '导出 SVG': 'Izvezi SVG', '导出 CAD 图纸': 'Izvezi CAD crteže', '生成全部区域 + 总图的 CAD 图纸（DXF），风格同参考图': 'Napravi CAD crteže (DXF) svih zona i mape', '图纸语言': 'Jezik crteža', '中英双语': 'Kineski + engleski', '中塞双语': 'Kineski + srpski', '中文': 'Kineski', '塞尔维亚语': 'Srpski', '放大': 'Uvećaj', '缩小': 'Umanji', '适应窗口': 'Prilagodi',
  '端口级跨区连线': 'Veze između zona (portovi)', '光缆总图（区域级）': 'Mapa optike (nivo zone)', '配线架级去向': 'Trase sa ODF-a', '皮带系统': 'Sistem traka', '端口级（条数）': 'Po portovima (broj)', '光缆': 'Optički kabl', '重新排布': 'Rasporedi ponovo', '保存布局': 'Sačuvaj raspored', '把当前节点位置存进台账，下次打开保持不变': 'Čuva raspored u evidenciji',
  '光缆总图中的地点（不在本台账的区域里）': 'Mesto sa mape optike (nije zona u evidenciji)', '图形库加载失败，刷新页面再试。': 'Biblioteka nije učitana; osvežite stranicu.', '布局已记下，保存后生效': 'Raspored je zabeležen; sačuvajte da važi',
  '连接拓扑': 'Topologija', '机柜面板': 'Paneli u ormaru', '机柜': 'Ormar', '显示全部连线': 'Prikaži sve veze', '导出图纸 ▾': 'Izvoz ▾', '导出图纸': 'Izvoz crteža', '取消选中': 'Poništi izbor', 'CAD 图纸包含全部区域和总图。SVG 只导出当前看到的这张图。': 'CAD sadrži sve zone i mapu. SVG izvozi samo prikazanu šemu.',
  '配线架 ODF': 'Optički razdelnici (ODF)', '收发器 / 光端机': 'Optički konvertori', '服务器 · PLC · 终端': 'Serveri · PLC · krajnji uređaji', '现场设备 / 终端': 'Uređaji na terenu', '外部地点': 'Mesta van zona', '（具体配线架未对应）': '(razdelnik nije određen)',
  '点设备看它接了哪里，点线看端口；滚轮缩放，拖动平移': 'Klik na uređaj pokazuje veze, klik na liniju portove; točkić zumira, prevlačenje pomera', '点端口显示整条线路；点设备显示它的全部连线': 'Klik na port pokazuje celu liniju; klik na uređaj sve njegove veze',
  '无编号': 'bez broja', '条连线': 'veza', '连线明细': 'Detalji veze', '端口级连线': 'Veze po portovima', '光缆去向记录': 'Zapisi o trasama', '这里还没有登记设备': 'Ovde još nema uređaja', '有端口记录': 'Portovi upisani', '只有光缆记录': 'Samo zapis o kablu', '调整位置': 'Pomeri zone', '拖动区域卡片，改变总图上的位置': 'Prevucite zone da promenite raspored', '恢复默认位置': 'Početni raspored',
  '车间之间的连接': 'Veze između zona', '点区域看明细，双击进入区域图': 'Klik na zonu za detalje, dvoklik otvara šemu', '通往外部地点的光缆': 'Optički kablovi ka drugim mestima', '从左往右走；线上是芯数或配线架；↗ 表示该地点已画在别处': 'Čita se sleva nadesno; na liniji su vlakna ili ODF; ↗ = mesto je već nacrtano', '打开区域图': 'Otvori šemu', '按住拖动': 'Prevucite', '部分待核实': 'Delom za proveru',
  '拖动区域卡片到合适的位置，再点“保存布局”': 'Prevucite zone, pa kliknite „Sačuvaj raspored”', '滚轮缩放，拖动平移；上方搜索可直接定位设备、线缆和地点': 'Točkić zumira, prevlačenje pomera; pretraga gore nalazi uređaj, kabl ili mesto', '通往': 'Vodi ka', '明细': 'Detalji', '没有登记去向': 'Nema upisane trase', '未使用的配线架': 'Neiskorišćeni ODF', '机柜和设备': 'Ormari i uređaji',
  '没有找到。可以输入设备名、IP、线缆编号或地点': 'Nema rezultata. Probajte naziv uređaja, IP, broj kabla ili mesto', '地点': 'Mesto', '搜索设备、IP、线缆编号、地点': 'Uređaj, IP, br. kabla, mesto', '搜索（按 / 或 Ctrl+K）': 'Pretraga (/ ili Ctrl+K)', '文件 ▾': 'Fajl ▾', '配线架': 'ODF', '追线': 'Praćenje linije',
  // forms
  'A 端': 'Kraj A', 'B 端': 'Kraj B', '其他': 'Ostalo', '（ODF 同一端口可登记两次：前面板跳线 + 后面光缆）': ' (ODF port može dvaput: spojni kabl napred + kabl pozadi)', '写法：01–24口；光口1–4；X1P1、X2P1（“–”表示范围，“；”分组）': 'Format: 01–24口; 光口1–4; X1P1, X2P1 („–” opseg, „;” razdvaja grupe)',
  // settings
  '下拉选项': 'Padajuće liste', '每行一个选项。导出时会写回“下拉选项”工作表，并自动扩大 Excel 里的下拉范围。': 'Jedna opcija po redu. Pri izvozu se upisuje u list sa opcijama.', '应用下拉选项': 'Primeni liste', '绘图要求': 'Zahtevi za crtež', '区域图默认按这里的选择显示；导出时写回“绘图要求”工作表。': 'Šema zone koristi ove izbore; pri izvozu se upisuju u xlsx.', '应用绘图要求': 'Primeni zahteve', '总图地名对照': 'Nazivi mesta na mapi', '应用': 'Primeni',
  '光缆总图里的地名写法和本表区域不一致时，在这里对照。每行：区域 = 别名1, 别名2。只保存在本页面，不写进 xlsx。': 'Povezuje nazive mesta sa zonama. Po redu: zona = naziv1, naziv2. Ne upisuje se u xlsx.', '术语对照（中文 = English）': 'Rečnik (kineski = prevod)', '保存与导出': 'Čuvanje i izvoz', '术语对照': 'Rečnik',
  '恢复这些修改': 'Vrati ove izmene', '丢弃': 'Odbaci', '用导入的表替换当前数据': 'Zameni podatke uvezenom tabelom', '本地文件 · ': 'Lokalni fajl · ', '已导入，记得点“保存”': 'Uvezeno; ne zaboravite „Sačuvaj”', '这个视图不能保存': 'Ovde se ne može sačuvati', '正在连接保存功能…': 'Povezivanje…', '已同步更新': 'Ažurirano', '是': 'Da', '否': 'Ne', '检查问题': 'Problemi', '设备类型': 'Tipovi uređaja', '是/否': 'Da/Ne',
  '光口': 'Optički', '电口': 'Električni', '光': 'optički', '电': 'električni', '上': 'gore', '下': 'dole', '光口1': 'Optički 1', '光口2': 'Optički 2', '电口1': 'Električni 1', '电口2': 'Električni 2',
  '这里是本地预览，不能保存到页面；可以导出 xlsx。': 'Lokalni pregled: ne može se sačuvati; možete izvesti xlsx.', '保存功能不可用': 'Čuvanje nije dostupno',
  '本次要画的范围': 'Šta se crta', '输出格式': 'Format', '参考图文件名': 'Fajl referentnog crteža', '设备画成前面板端口排列': 'Uređaji kao redovi portova', '画出空闲端口': 'Crtaj slobodne portove', '光纤与网线区分颜色/线型': 'Razlikuj optiku i mrežni kabl', '标注线缆编号': 'Upiši brojeve kablova', '“待核实”用红色虚线': '„Za proveru” crvenom isprekidanom', '跨区域连线画断点并标去向': 'Prekini linije između zona i upiši odredište', '其他要求': 'Ostali zahtevi',
  '例如：二车间-磨矿配电室；或“总图”': 'npr. 二车间-磨矿配电室 ili „总图”', '参考图请转成 DXF 一起发': 'Referentni crtež u DXF formatu', '每台设备画一排端口方框并标端口号': 'Red numerisanih portova za svaki uređaj', '空闲端口用灰色显示，方便以后扩容': 'Slobodni portovi sivo, za proširenje', '标注“至 XX区域 XX设备 XX口”': 'Oznaka „do zone / uređaja / porta”',
  '给 AI 的说明': 'Uputstvo za AI', '复制说明': 'Kopiraj uputstvo', '查看说明': 'Prikaži uputstvo', '文件里附了一份说明，写清了用途、数据位置、各字段含义和规则。把这个 HTML 交给 AI 时，它能据此读懂并修改数据；也可以复制下来单独发给 AI。': 'Fajl sadrži opis namene, podataka i pravila, pa AI može da ga čita i menja. Opis možete i kopirati.',
  // lists & terms
  '词库': 'Rečnik', '核对类别': 'Kategorije provere', '图表处理': 'Prikaz na crtežu', '光缆层级': 'Nivoi trasa', '去向状态': 'Status trase', '＋ 新增选项…': '+ Nova opcija…', '新增下拉选项': 'Nova opcija', '列表': 'Lista', '新选项（中文）': 'Nova opcija (kineski)', '新术语（中文）': 'Nov izraz (kineski)',
  '中文空着时直接用英文作为选项。也可以在“词库”页里改。': 'Ako kineski ostane prazan, koristi se prevod. Liste se menjaju i na strani „Rečnik”.', '请填写选项': 'Upišite opciju', '这个选项已经有了': 'Ova opcija već postoji', '选项里不能有“=”': 'Opcija ne sme sadržati „=”', '中文里不能有“=”': 'Kineski tekst ne sme sadržati „=”', '中文和英文都要填': 'Popunite oba polja',
  '表格里的下拉框也可以直接选“＋ 新增选项…”。': 'I u tabelama možete izabrati „+ Nova opcija…”.', '在用': 'U upotrebi', '用于': 'Koristi se u', '上移': 'Gore', '下移': 'Dole', '固定': 'fiksno', '在表里查看': 'Prikaži u tabeli', '程序按这个名字判断，中文不能改': 'Program koristi ovaj naziv; kineski se ne menja', '删除选项': 'Obriši opciju', '以“区域级”“配线架级”“设备级”开头的层级才会画进总图。': 'Na mapi se crtaju samo nivoi zone, ODF-a i uređaja (区域级, 配线架级, 设备级).',
  '搜索术语': 'Traži izraz', '按文本编辑…': 'Uredi kao tekst…', '按文本编辑术语对照': 'Uredi rečnik kao tekst', '下拉选项与术语对照': 'Padajuće liste i rečnik', '打开词库': 'Otvori rečnik', '不在下拉列表中，确认要手填吗？': 'Nije u listi. Upisati ipak?', '该设备不在设备清单里，请先到设备清单登记。': 'Uređaj nije u spisku; prvo ga dodajte.',
  // work-record system
  '导入台账 HTML': 'Uvezi HTML evidenciju', '导入以前单独使用的 HTML 台账文件，替换当前数据': 'Uvozi raniji HTML fajl evidencije i zamenjuje podatke', '还没有台账数据。请导入以前单独使用的 HTML 台账文件，或直接新增设备。': 'Evidencija je prazna. Uvezite raniji HTML fajl ili dodajte uređaje.', '还没有台账数据，请联系管理员导入。': 'Evidencija je prazna. Obratite se administratoru.',
  '这个文件里没有台账数据，不能导入。请选择网络连线台账的 HTML 文件。': 'U fajlu nema podataka evidencije. Izaberite HTML fajl mrežne evidencije.', '用导入的文件替换当前数据': 'Zameni podatke uvezenim fajlom', '可以用“撤销”退回。': 'Može se vratiti sa „Poništi”.', '你只有查看权限，不能修改。': 'Imate samo pravo pregleda, ne i izmene.', '只读': 'Samo pregled',
  '已保存，大家打开都能看到。': 'Sačuvano. Izmene sada vide svi.', '保存到服务器 (Ctrl+S)': 'Sačuvaj na server (Ctrl+S)', '有人刚保存了新版本，你的修改没有覆盖它。': 'Neko je upravo sačuvao novu verziju; vaše izmene je nisu zamenile.', '重新载入': 'Učitaj ponovo', '重新载入后，你的修改会作为草稿保留，可以选择恢复。': 'Posle učitavanja vaše izmene ostaju kao nacrt koji možete vratiti.',
  '登录已过期，请重新登录后再保存。': 'Prijava je istekla. Prijavite se ponovo, pa sačuvajte.', '网络不通，修改仍在页面上，请稍后再保存。': 'Nema veze. Izmene su i dalje na stranici; sačuvajte kasnije.', '历史版本': 'Istorija verzija', '版本': 'Verzija', '保存人': 'Sačuvao/la', '恢复这个版本': 'Vrati ovu verziju', '当前': 'Trenutna', '还没有保存记录': 'Još ništa nije sačuvano',
  '服务器保留最近 100 个版本。恢复后要点“保存”才生效。': 'Server čuva poslednjih 100 verzija. Vraćena verzija važi tek kada je sačuvate.', '把这个版本的数据放回来？': 'Vratiti podatke iz ove verzije?', '已放回，记得点“保存”': 'Vraćeno; ne zaboravite „Sačuvaj”', '恢复版本': 'Vraćanje verzije', '读取失败': 'Učitavanje nije uspelo', '当前数据': 'Trenutni podaci', '通过 AI': 'preko AI',
  '译文语言': 'Jezik prevoda', '中文（原文）': 'Kineski (original)', '已移到“词库”页：可以逐条新增、改名（表里同步改）、删除，并填写英文和塞语。': 'Sada je na strani „Rečnik”: dodavanje, preimenovanje (menja i tabele), brisanje, engleski i srpski naziv.', '译文空着时自动翻译（灰字为自动译名）。改中文会同步改掉表里所有用到它的单元格。': 'Prazan prevod = automatski (sivo). Promena kineskog menja sve ćelije koje ga koriste.',
  '外文界面、外文 xlsx 和 CAD 图纸都用这张表翻译。名称会按词逐段替换，长词优先。': 'Koristi se za prikaz, xlsx i CAD na stranim jezicima. Nazivi se prevode deo po deo, prvo duži izrazi.', '标“固定”的选项程序要用来判断（画图、检查），中文不能改、不能删，译文可以改。': 'Opcije „fiksno” koristi program: kineski se ne menja i ne briše, prevod može.', '每行：中文 = 译文': 'Po redu: kineski = prevod', '中文和译文都要填': 'Popunite kineski i prevod', '新选项的译文': 'Prevod',
  '设备不在清单里：': 'Uređaj nije u spisku: ', '导出失败：': 'Izvoz nije uspeo: ', '导入失败：': 'Uvoz nije uspeo: ', '保存失败：': 'Čuvanje nije uspelo: ', '生成 HTML 失败：': 'HTML nije napravljen: ', '下载没有完成：': 'Preuzimanje nije završeno: ', '。修改仍在页面上，请稍后再试。': '. Izmene su i dalje na stranici; pokušajte kasnije.', '恢复草稿': 'Vraćanje nacrta', '数据太大，保存不了。': 'Podaci su preveliki.', '调整下拉选项顺序': 'Redosled opcija', '叠层方向待确认': 'Gornji / donji panel za proveru', '条': '',
};

const UI_PAT_SR = [
  [/^(\d+) \/ (\d+) 行$/, '$1 / $2 redova'], [/^上次保存 (.+)$/, 'Sačuvano $1'], [/^本地文件 · 上次保存 (.+)$/, 'Lokalni fajl · sačuvano $1'],
  [/^柜内 (\d+) 台 · 终端\/去向 (\d+) 个$/, 'u ormarima: $1 · na terenu: $2'], [/^光纤 (\d+) · 网线 (\d+)$/, 'Optika $1 · mrežni $2'],
  [/^共 (\d+) 项，未填核对结果$/, 'ukupno $1, bez rezultata'], [/^设备清单里有 (\d+) 行设备名重复$/, 'Redova sa istim nazivom uređaja: $1'],
  [/^(\d+) 台设备 · (\d+) 条区域内连线$/, 'uređaja: $1 · veza u zoni: $2'], [/^(\d+) 条$/, '$1'],
  [/^端口 (\d+)\/(\d+) 在用$/, 'zauzeto portova: $1/$2'], [/^检查：(.+)$/, m => 'Kontrola: ' + trUI(m[1])],
  [/^(新增|编辑) · (.+)$/, m => (m[1] === '新增' ? 'Dodaj · ' : 'Izmeni · ') + trUI(m[2])], [/^追线 · (.+)$/, 'Praćenje · $1'],
  [/^最近修改：(.+)$/, m => 'Poslednja izmena: ' + trUI(m[1])], [/^撤销：(.+)$/, m => 'Poništi: ' + trUI(m[1])], [/^重做：(.+)$/, m => 'Ponovi: ' + trUI(m[1])],
  [/^分支 (\d+)$/, 'Grana $1'], [/^备注：(.+)$/, 'Napomena: $1'],
  [/^(→ .+?)（([^，（]*)，([^，）]+)）$/, m => `${m[1]} (${m[2] || 'bez broja'}, ${trUI(m[3])})`],
];

const DATA_PAT_SR = [
  [/第(\d+)行/g, ' red $1 '], [/第(\d+)/g, ' red $1 '], [/(\d+)行/g, 'red $1'], [/(\d+)芯/g, '$1 vlakana '], [/？芯/g, '? vlakana '],
  [/[(（]新[)）]/g, ' (novo) '], [/([A-Za-z0-9])进$/, '$1 ulaz'], [/([A-Za-z0-9])出$/, '$1 izlaz'], [/？/g, '?'],
  [/负(\d+)/g, ' nivo -$1 '], [/(\d+)水平/g, ' nivo $1 '], [/(^|[^A-Za-z])([A-Z])区/g, '$1 zona $2 '], [/(\d+)号带/g, ' traka br.$1 '], [/^新(?=[一-鿿])/, 'Novi/a '], [/(\d+)箱/g, ' kutija $1 '],
];

const DEFAULT_GLOSSARY_SR = [
  '一车间 = Pogon 1', '二车间 = Pogon 2', '磨矿车间 = Mlevenje', '浮选车间 = Flotacija', '压滤车间 = Filter presa', '碎矿区域 = Drobljenje', '中间矿仓 = Međubunker rude', '铜精矿泵房 = Pumpna st. konc. bakra',
  '破碎配电室 = RP Drobljenje', '磨矿配电室 = RP Mlevenje', '浮选配电室 = RP Flotacija', '尾矿配电室 = RP Jalovina', '破碎车间 = Pogon drobljenja',
  '二车间破碎 = P2 Drobljenje', '二车间磨矿 = P2 Mlevenje', '二车间浮选 = P2 Flotacija', '二车间尾矿 = P2 Jalovina',
  '磨矿 = Mlevenje', '浮选 = Flotacija', '压滤 = Filter presa', '碎矿 = Drobljenje', '破碎 = Drobljenje', '铜精矿 = Konc. bakra', '尾矿 = Jalovina', '脱水 = Odvodnjavanje',
  '网络柜 = Mrežni ormar', '控制站 = Upravljačka stanica', '顽石破碎 = Drobljenje šljunka', '机柜 = Ormar', '交换机 = Svič', '光纤收发器 = Optički konvertor', '收发器 = Konvertor', '视频光端机 = Video optički konvertor', '光端机 = Optički primopredajnik',
  '工控机 = Industrijski PC', '服务器 = Server', '存储 = Skladište podataka', '储存器 = Skladište podataka', '监控存储 = Snimač nadzora', '摄像头 = Kamera', '其他 = Ostalo',
  '光跳线（接头未记录） = Optički spojni kabl (konektor nije upisan)', '光跳线 = Optički spojni kabl', '光缆（柜间） = Optički kabl (između ormara)', '光纤（类型未记录） = Optika (tip nije upisan)', '室外光缆 = Spoljni optički kabl', '网线（类别未记录） = Mrežni kabl (kategorija nije upisana)', '网线 = Mrežni kabl',
  '未记录 = nije upisan', '已核实 = Provereno', '待核实 = Za proveru', '未在用 = Nije u upotrebi', '已记录 = Upisano', '是 = Da', '否 = Ne',
  '区域级（光缆总图） = Nivo zone (mapa optike)', '配线架级（原表） = Nivo ODF-a (izvorna tabela)', '配线架级（已核实） = Nivo ODF-a (provereno)', '配线架级（推断） = Nivo ODF-a (pretpostavka)', '设备级（皮带系统） = Nivo uređaja (sistem traka)',
  '操作台 = Pult', '操作员站 = Operaterska stanica', '工程师站 = Inženjerska stanica', '中控 = Komandna sala', '中控室 = Komandna sala', '皮带秤 = Tračna vaga', '皮带 = Traka', '球机 = PTZ kamera', '监控大屏 = Video zid', '监控 = Video nadzor', '解码器 = Dekoder', '配电室 = Razvodno postrojenje',
  '高压室 = VN prostorija', '低压 = NN', '电缆夹层 = Kablovski međusprat', '药剂间 = Prostorija za reagense', '网络箱 = Mrežna kutija', '浓密机 = Zgušnjivač', '铜硫 = Cu-S', '旋流器 = Hidrociklon', '渣浆 = Pulpa', '加球机 = Dodavač kugli', '破碎机 = Drobilica', '通讯 = Komunikacija', '数采 = Akvizicija podataka', '水泵房 = Pumpna stanica',
  '水处理 = Prerada vode', '化验楼 = Laboratorija', '调度中心 = Dispečerski centar', '调度 = Dispečer', '车间 = Pogon', '二楼 = 1. sprat', '隔间 = Prostorija', '路 = kanal', '海康 = Hikvision', '营地 = Kamp', '变电站 = Trafostanica', '仓库 = Magacin', '办公楼 = Upravna zgrada', '主井 = Glavno okno', '井 = Okno',
  '光缆去向不明 = Trasa optike nepoznata', '光缆去向待核实 = Trasa optike za proveru', '去向不明（？？） = Odredište nepoznato (??)', '收发器电口 = Električni port konvertora', '连线待核实 = Veza za proveru', '对端配线架 = ODF na drugom kraju', '地点确认 = Potvrditi mesto', '叠层方向待确认 = Gornji/donji panel za proveru',
  '总览图虚线 = Isprekidano na mapi', '光缆去向表 / 总览图红色 = Tabela trasa / crveno na mapi', '图上该端口标“？？” = Port označen „??” na crtežu', '设备清单备注 = Napomena u spisku uređaja', '图上红色，名称后加“？？” = Crveno na crtežu, „??” iza naziva', '总览图分开画 = Odvojeno na mapi',
  '一车间主表 = Glavna tabela Pogona 1', '二车间表 = Tabela Pogona 2', '光缆总图 = Mapa optike', '总体 = ukupno', '跨配电室链路 = veze između RP', '皮带系统 = sistem traka', '用户补充 = dopunio korisnik', '问题清单回答 = odgovor iz liste pitanja', '待验证推断 = pretpostavka, za proveru', '现场确认 = potvrđeno na terenu',
  '光口 = Optički', '电口 = Električni', '(上) = (gore)', '(下) = (dole)', '(光) = (optički)', '(电) = (električni)', '(进) = (ulaz)', '(出) = (izlaz)', '上块 = gornji panel', '下块 = donji panel',
  '自动化 = automatika', '合用 = zajednički', '新拉 = novi kabl', '没用了 = više se ne koristi', '没接上 = nije povezano', '架空 = vazdušno', '计划 = planirano', '芯数未注明 = broj vlakana nije naveden', '可能是 = verovatno', '可能 = verovatno', '推测 = pretpostavka', '现场光缆 = optički kabl na terenu', '现场 = Teren', '模块 = Modul', '系统 = Sistem', '设备 = Uređaj', '网络 = mreža', '主机 = Računar',
  '一号 = br.1', '二号 = br.2', '三号 = br.3', '一楼 = Prizemlje', '地下 = Podzemno', '地底 = Podzemno', '地表 = Površina', '至 = do', '到 = do', '中间箱 = Spojna kutija', '接入箱 = Pristupna kutija', '转接箱 = Prelazna kutija', '视屏转接箱 = Video prelazna kutija', '箱变 = Kompaktna trafostanica', '熔纤盒 = Kutija za splajsovanje', '跳线 = spojni kabl',
  '值班室 = Dežurna soba', '给料 = Dodavanje', '隔膜泵房 = Zgrada membranskih pumpi', '隔膜泵 = Membranska pumpa', '充填车间 = Pogon zapunjavanja', '充填站 = Stanica za zapunjavanje', '充填 = Zapunjavanje', '提升机 = Izvozna mašina', '采矿厂 = Rudnik', '井口 = Ušće okna', '工程师 = Inženjer', '串口设备联网 = Povezivanje serijskih uređaja', '卸载站信号台 = Signalni pult istovarne stanice', '驱动站 = Pogonska stanica',
  '高位水池 = Visinski rezervoar vode', '截渗坝 = Brana protiv proceđivanja', '综保 = Zaštitni relej', '远动柜 = Ormar daljinskog upravljanja', '在线分析仪 = Onlajn analizator', '石灰乳 = Krečno mleko', '药剂房 = Zgrada za reagense', '药剂 = Reagensi', '风机房 = Ventilatorska stanica', '鼓风机 = Duvaljka', '机电车间 = Elektromašinski pogon', '粗矿 = Krupna ruda', '颚破 = Čeljusna drobilica', '球磨机 = Mlin sa kuglama',
  '地磅房 = Kolska vaga', '平台 = Platforma', '尾矿库 = Jalovište', '锅炉房 = Kotlarnica', '维修车间 = Radionica', '重机队 = Teška mehanizacija', '取水泵房 = Vodozahvatna pumpna stanica', '中间矿堆 = Međudeponija rude', '新浮选厂房 = Nova zgrada flotacije', '厂前回水 = povratna voda ispred fabrike', '原标注 = prvobitna oznaka', '未使用 = Ne koristi se', '什么都没接 = ništa nije povezano',
  '浮磨 = Flotacija-mlevenje', '区域 = Zona', '康耐德 = Konnad', '监控箱 = Kutija nadzora', '监控电脑 = PC za nadzor', '电脑 = PC', '大屏 = Video zid', '机房 = Tehnička prostorija', '门卫 = Portirnica', '通风机 = Ventilator', '停车场 = Parking', '新办公楼 = Nova upravna zgrada', '宿舍楼 = Smeštaj', '食堂 = Menza', '培训中心 = Centar za obuku', '活动中心 = Centar za aktivnosti', '搅拌站 = Betonjerka', '絮凝剂 = Flokulant',
  '中控台 = Komandni pult', '旧系统 = Stari sistem', '大门 = Glavna kapija', '主线 = glavna linija', '方向 = smer', '中部 = sredina', '带驱动站 = Pogonska stanica trake', '带尾轮 = Povratni bubanj trake', '数采上传外网测 = slanje podataka (spoljna mreža)', '选厂 = Koncentrator', '淋浴房 = Kupatilo', '下部带 = donja traka', '许继 = XJ', '电力 = energetika',
  '六大系统 = šest glavnih sistema', '电力监控 = nadzor elektroenergetike', '尾矿车间 = Pogon jalovine', '西 = zapad', '东 = istok', '旧 = stari', '主副 = glavni/pomoćni', '皮带驱动站 = Pogonska stanica trake', '皮带PLC柜 = PLC ormar trake', '带PLC柜 = PLC ormar trake', '带尾轮配电室 = RP povratnog bubnja trake', '调度楼 = Dispečerska zgrada', '溜井 = Rudna sipka', '监控室 = Soba za nadzor', '压滤机 = Filter presa', '新PLC = novi PLC', '电力综保 = Zaštitni relej',
  '绿化车间 = Služba za zelenilo', '硫精矿库 = Skladište konc. sumpora', '新斜坡道 = Nova rampa', '膜处理 = Membranska prerada', '新充填站 = Nova stanica za zapunjavanje', '原图写法 = kao na izvornom crtežu', '视频 = Video',
  '图上写“New Flotation Building？？” = Na crtežu piše „New Flotation Building??”', '图上写“1#柜 5#OFD？？” = Na crtežu piše „Orm.1 5#OFD??”', '图上写“5#柜 1#OFD？？” = Na crtežu piše „Orm.5 1#OFD??”',
  '11-18 答复：填名称后接？？，之后核查 = Odgovor 18.11: upisati naziv i ??, proveriti kasnije', '11-18 答复：光缆无标签，你就写猜测这样，待核实 = Odgovor 18.11: kabl nema oznaku; upisati pretpostavku, za proveru',
  '11-18 答复：先不填，核对完后再进行猜测 = Odgovor 18.11: zasad prazno, posle provere', '11-18 答复：先按分开画 = Odgovor 18.11: zasad crtati odvojeno',
].join('\n');

const CAD_SR = {
  '整架光缆去向': 'Ceo kabl vodi do', '同根光缆': 'Isti kabl', '网络拓扑图（端口级）': 'Topologija mreže (nivo portova)', '配线架未对应': 'ODF nije određen', '未找到跨区光缆': 'Nema kabla između zona', '（同上）': '(vidi gore)', '总图': 'Mapa optike',
  '各车间 / 配电室 跨区光缆总览': 'Pogoni / RP · pregled optike između zona', '芯': 'vlakana', '图纸目录': 'Spisak crteža', '跳转到': 'Idi na', '未记录': 'nije upisan', '图例': 'Legenda', '说明': 'Napomene', '光纤跳线': 'Optički spojni kabl', '室外光缆（粗）': 'Spoljni optički kabl (deblje)', '网线': 'Mrežni kabl',
  'PROFINET（PLC 口）': 'PROFINET (PLC port)', '红色 = 待核实': 'Crveno = za proveru', '浅灰 = 未在用（不亮灯）': 'Svetlosivo = nije u upotrebi (lampica ne svetli)', '中断点：线在此断开，箭头旁注明对端设备、端口和线缆编号': 'Prekid: linija staje ovde; uz strelicu su uređaj, port i broj kabla na drugom kraju', '终端：线接到现场设备（PLC、摄像头等），端口未记录': 'Kraj: linija ide do uređaja na terenu (PLC, kamera…); port nije upisan',
  '灰色端口 = 空闲（表中没有连线）': 'Siv port = slobodan (nema veze u tabeli)', '设备按机柜竖向排列（ODF→交换机→收发器→PLC，各类按序号从上到下），端口 01 对齐。': 'Uređaji su po ormarima, odozgo nadole (ODF → svič → konvertor → PLC, po broju); port 01 je poravnat.',
  '现场连线从设备下方引出：同柜上下相邻设备画实线（走柜体右侧），其余用箭头标注；出区光缆（远端）放在设备上方。': 'Veze izlaze ispod uređaja: susedni uređaji u ormaru spojeni su punom linijom (desna strana), ostali strelicom; kablovi van zone su iznad uređaja.', '柜体上方 = 出柜光缆（ODF 后面），括号内为同一根光缆，括号上写去向；箭头旁为对端芯号和线缆编号。': 'Iznad = kablovi iz ormara (zadnja strana ODF-a); zagrada označava jedan kabl i odredište; uz strelicu su vlakno i broj kabla.',
  '线缆编号与《端口级拓扑数据表》连接表一致，可按编号在表中查到两端和备注。': 'Brojevi kablova su isti kao u tabeli veza; po broju se nalaze oba kraja i napomena.', '端口数按表中记录推算（ODF 取 12/24 芯，交换机取常见口数），以现场为准。': 'Broj portova je procenjen iz zapisa (ODF 12/24, uobičajeni svičevi); merodavno je stanje na terenu.',
  '图名': 'Naziv', '区域': 'Zona', '数据来源': 'Izvor', '日期': 'Datum', '范围': 'Obuhvat', '端口级拓扑数据表.xlsx（连接表 / 设备清单）': 'Tabela topologije (veze / uređaji)', '端口级拓扑数据表.xlsx（连接表 / 光缆去向）': 'Tabela topologije (veze / trase optike)',
  '跨区光缆（两端配线架已对应）': 'Kabl između zona (oba ODF-a poznata)', '红色 = 推断 / 待核实': 'Crveno = pretpostavka / za proveru', '虚线 = 只在光缆总图上有，配线架未对应': 'Isprekidano = samo na mapi optike, ODF nije određen', '浅灰虚线 = 光缆未接 / 未使用': 'Svetlosivo isprekidano = kabl nije povezan / ne koristi se', '车间 / 配电室（粗框）': 'Pogon / RP (debeo okvir)', '其他站点（细框）': 'Drugo mesto (tanak okvir)',
  '线左端 = 本侧配线架，线右端 = 对端配线架；线上为用途 / 芯数；各芯的端口级接法见各区域图。': 'Levo = ODF na ovoj strani, desno = ODF na drugoj; na liniji namena / broj vlakana; veze po portovima su na šemama zona.', '“总图”指《光缆总图》里的区域级走向（芯数）；没有标“总图”的取自主表 / 二车间表的配线架记录。': '„Mapa optike” = trasa na nivou zone (broj vlakana); ostalo je iz zapisa o ODF-u.',
  '一车间磨矿 → 各区跨区光缆总览': 'Mlevenje Pogona 1 → pregled optike između zona', '一车间 6 区 + 二车间 4 配电室 + 外部站点': 'Pogon 1 (6 zona) + Pogon 2 (4 RP) + druga mesta', '按住 Ctrl 点箭头文字、括号或方框，可跳到对端设备或对应图纸；“视图管理器”里每台设备都有命名视图。': 'Ctrl+klik na oznaku, zagradu ili okvir vodi do uređaja ili crteža na drugom kraju; svaki uređaj ima imenovan pogled (View Manager).',
};
const SHEET_SR = { 'IP 地址表': 'IP adrese', '设备清单': 'Uređaji', '连接表': 'Veze', '待核对清单': 'Stavke za proveru', '光缆去向': 'Trase optike', '下拉选项': 'Liste', '绘图要求': 'Zahtevi za crtež', '设备模板': 'Šabloni uređaja', '区域前缀': 'Prefiksi zona' };
