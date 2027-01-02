// 外部接口密钥（命令行 / MCP）的三语文案。合并进 i18n.js 的 ak。
const zh = {
  title: '外部接口', ent: '外部接口密钥', mine: '我的接口密钥', intro: '用命令行工具或本机的 AI 工具（MCP）查询本系统。只能查询，不能修改；能看到的内容不超过账号自己的权限，人名用代号代替。',
  warn: '连接外部 AI 服务时，查到的内容会发给那家公司。请只连接本机模型，或公司批准的服务。',
  off: '外部接口没有打开，现有密钥都不能用。请联系系统运维人员。', noPerm: '你的角色没有「外部接口密钥」权限，不能新建。',
  add: '新建密钥', name: '用途', namePh: '例如：办公室电脑的本地模型', tools: '能查什么', days: '有效期', nDays: '{n} 天', create: '新建', none: '还没有密钥', limit: '最多 10 把，先撤销不用的。',
  tool: { search_tasks: '任务', equipment_history: '设备历史', on_duty: '在岗情况', search_documents: '设备资料', search_spares: '备件库存' },
  once: '密钥只显示这一次，请现在复制保存，不要发给别人。', copy: '复制', copied: '已复制', copyFail: '复制不了，请手动选中复制', saved: '我已保存',
  how: '怎么用', how1: '下载 mica 程序，运行 {c}，填服务器地址和这把密钥。', how2: '命令行：例如 {c}。', how3: 'AI 工具：在它的 MCP 设置里，命令填 mica 程序的完整路径，参数填 {c}。',
  until: '{x} 到期', expired: '已过期', used: '上次使用 {x}', unused: '没用过', revoke: '撤销', revokeAsk: '撤销「{n}」？用它的工具会马上不能查询，不能恢复。',
  enable: '打开外部接口', enableHint: '默认关闭。打开后，角色里有「外部接口密钥」权限的人可以给自己建密钥。关闭后所有密钥马上停用，再打开时恢复。',
  all: '全部密钥（{n}）', inactive: '现在不能用',
}
const sr = {
  title: 'Spoljni pristup', ent: 'ključ za spoljni pristup', mine: 'Moji ključevi za pristup', intro: 'Za upite iz komandne linije ili iz AI alata na ovom računaru (MCP). Samo čitanje, bez izmena; vidi se najviše ono što vaš nalog sme da vidi, a umesto imena stoje šifre.',
  warn: 'Ako povežete spoljni AI servis, rezultati se šalju toj firmi. Povezujte samo lokalni model ili servis koji je firma odobrila.',
  off: 'Spoljni pristup je isključen i nijedan ključ ne radi. Obratite se sistemskom administratoru.', noPerm: 'Vaša uloga nema pravo „Ključevi za spoljni pristup”, pa ne možete da napravite ključ.',
  add: 'Novi ključ', name: 'Namena', namePh: 'npr. lokalni model na kancelarijskom računaru', tools: 'Šta sme da se pretražuje', days: 'Važi', nDays: '{n} dana', create: 'Napravi', none: 'Još nema ključeva', limit: 'Najviše 10 ključeva. Prvo opozovite one koje ne koristite.',
  tool: { search_tasks: 'Zadaci', equipment_history: 'Istorija opreme', on_duty: 'Ko je na dužnosti', search_documents: 'Dokumentacija opreme', search_spares: 'Zalihe delova' },
  once: 'Ključ se prikazuje samo sada. Kopirajte ga i sačuvajte, i nikome ga ne šaljite.', copy: 'Kopiraj', copied: 'Kopirano', copyFail: 'Kopiranje nije uspelo, označite i kopirajte ručno', saved: 'Sačuvano je',
  how: 'Kako se koristi', how1: 'Preuzmite program mica, pokrenite {c} i unesite adresu servera i ovaj ključ.', how2: 'Komandna linija: na primer {c}.', how3: 'AI alat: u MCP podešavanjima kao komandu unesite punu putanju programa mica, a kao argument {c}.',
  until: 'ističe {x}', expired: 'istekao', used: 'poslednji put {x}', unused: 'nije korišćen', revoke: 'Opozovi', revokeAsk: 'Opozvati „{n}”? Alat koji ga koristi odmah gubi pristup i to ne može da se vrati.',
  enable: 'Uključi spoljni pristup', enableHint: 'Podrazumevano isključeno. Kad se uključi, ko u ulozi ima pravo „Ključevi za spoljni pristup” može sebi da napravi ključ. Isključivanje odmah zaustavlja sve ključeve; ponovnim uključivanjem opet rade.',
  all: 'Svi ključevi ({n})', inactive: 'trenutno ne radi',
}
const en = {
  title: 'External access', ent: 'external access key', mine: 'My access keys', intro: 'Query this system from the command line or from an AI tool on your computer (MCP). Read only. You see no more than your account allows, and names are replaced with codes.',
  warn: 'If you connect an external AI service, the results are sent to that company. Connect only a local model or a service the company has approved.',
  off: 'External access is off, so no key works. Contact the system administrator.', noPerm: 'Your role does not have the “External access keys” permission, so you cannot create keys.',
  add: 'New key', name: 'Purpose', namePh: 'e.g. local model on the office computer', tools: 'What it can query', days: 'Valid for', nDays: '{n} days', create: 'Create', none: 'No keys yet', limit: 'At most 10 keys. Revoke the ones you no longer use first.',
  tool: { search_tasks: 'Tasks', equipment_history: 'Equipment history', on_duty: 'Who is on duty', search_documents: 'Equipment documents', search_spares: 'Spare parts stock' },
  once: 'The key is shown only once. Copy and save it now, and do not share it.', copy: 'Copy', copied: 'Copied', copyFail: 'Could not copy. Select the text and copy it yourself', saved: 'I have saved it',
  how: 'How to use it', how1: 'Download the mica program, run {c}, then enter the server address and this key.', how2: 'Command line: for example {c}.', how3: 'AI tool: in its MCP settings, enter the full path of the mica program as the command and {c} as the argument.',
  until: 'expires {x}', expired: 'expired', used: 'last used {x}', unused: 'never used', revoke: 'Revoke', revokeAsk: 'Revoke “{n}”? The tool using it loses access at once, and this cannot be undone.',
  enable: 'Turn on external access', enableHint: 'Off by default. When on, anyone whose role has the “External access keys” permission can create keys for themselves. Turning it off stops all keys at once; turning it on again lets them work again.',
  all: 'All keys ({n})', inactive: 'not usable now',
}
export default { zh, sr, en }
