// 飞书问答（系统设置里的卡片和「AI 问答」页的绑定）的三语文案。
export default {
  zh: {
    title: '飞书问答', intro: '员工在飞书里私聊机器人提问，按各自账号的权限回答；批准过的群里 @ 机器人，可看运行状态和异常数量。默认关闭。服务器要能访问飞书；不需要开放任何入站端口。',
    how: '怎么开通', s1: '打开 open.feishu.cn 开发者后台，创建「企业自建应用」，添加「机器人」能力。', s2: '权限管理里开通：im:message.p2p_msg:readonly（读取单聊消息）、im:message.group_at_msg:readonly（读取群里 @ 机器人的消息）和 im:message:send_as_bot（以应用身份发消息）。', s3: '把 App ID 和 App Secret 填到下面，打开启用并保存，状态应显示「已连接」。', s4: '回到飞书后台「事件与回调」：订阅方式选「使用长连接接收事件」，添加事件 im.message.receive_v1。', s5: '「版本管理与发布」里创建版本并发布。之后每个人在 MICA「AI 问答」页绑定自己的账号。',
    s6: '要在群里用：把机器人加进群，在群里 @ 它一次，再到下面批准这个群并选厂。',
    groups: '群（{n}）', group: '群尾号 {a}，{x} 申请', plant: '选厂', groupAsk: '批准群 {a}？群里所有人都能看到“{p}”的设备运行状态和异常数量。', groupRemove: '移除', groupRemoveAsk: '移除群 {a}？', 
    secret: 'App Secret', keep: '已保存，不改就留空', enable: '启用', on: '已连接', off: '未连接', disabled: '未启用', error: '连接出错：{x}', last: '最近收到消息：{x}', binds: '已绑定的账号（{n}）', remove: '解绑', removeAsk: '解除“{n}”的飞书绑定？', note: '发回飞书的回答会去掉人名、电话、邮箱、IP 等；飞书里查不到网络台账和公司级汇总，也不能改任何数据。绑定要在下面批准后才生效。',
    pending: '待批准', approve: '批准', approveAsk: '批准“{n}”用飞书提问？请先向本人确认是他自己发的绑定码。', waiting: '飞书绑定等待批准', 
    external: '允许外部 AI（DeepSeek；工单、设备、监测数值脱敏后会发出去）', who: '飞书账号尾号 {a}，{x} 申请', 
    link: '绑定飞书', linked: '已绑定飞书', unlink: '解绑飞书', unlinkAsk: '解除你的飞书绑定？', codeTitle: '绑定飞书', codeText: '在飞书里私聊 MICA 机器人，发送下面这行（{n} 分钟内有效，只能用一次）：', cmd: '绑定 {code}', done: '发完了',
  },
  sr: {
    title: 'Pitanja preko Feishu', intro: 'Zaposleni privatno pitaju bota u Feishu; odgovor je po pravima njihovog naloga. U odobrenim grupama pomen bota daje stanje rada i broj upozorenja. Podrazumevano isključeno. Server mora imati izlaz ka Feishu; ulazni portovi nisu potrebni.',
    how: 'Kako uključiti', s1: 'Na open.feishu.cn napravite internu aplikaciju i dodajte mogućnost „Bot”.', s2: 'Dozvole: im:message.p2p_msg:readonly (privatne poruke), im:message.group_at_msg:readonly (pomeni bota u grupama) i im:message:send_as_bot (slanje kao aplikacija).', s3: 'Unesite App ID i App Secret, uključite i sačuvajte; status treba da bude „povezano”.', s4: 'U Feishu „Events & callbacks” izaberite „long connection” i dodajte događaj im.message.receive_v1.', s5: 'Napravite i objavite verziju aplikacije. Zatim svako poveže svoj nalog na strani „AI pitanja”.',
    s6: 'Za grupe: dodajte bota u grupu, jednom ga pomenite, pa ovde odobrite grupu i izaberite pogon.',
    groups: 'Grupe ({n})', group: 'Grupa …{a}, zahtev {x}', plant: 'Pogon', groupAsk: 'Odobriti grupu …{a}? Svi u grupi videće stanje rada i broj upozorenja za „{p}”.', groupRemove: 'Ukloni', groupRemoveAsk: 'Ukloniti grupu …{a}?', 
    secret: 'App Secret', keep: 'Sačuvan; prazno = bez izmene', enable: 'Uključeno', on: 'povezano', off: 'nije povezano', disabled: 'isključeno', error: 'greška veze: {x}', last: 'Poslednja poruka: {x}', binds: 'Povezani nalozi ({n})', remove: 'Odveži', removeAsk: 'Prekinuti Feishu vezu za „{n}”?', note: 'Iz odgovora poslatih u Feishu uklanjaju se imena, telefoni, e-pošta, IP i slično; preko Feishu nema mrežnog registra ni zbirnih podataka preduzeća i ništa se ne menja. Veza važi tek kad je ovde odobrite.',
    pending: 'čeka odobrenje', approve: 'Odobri', approveAsk: 'Odobriti pitanja preko Feishu za „{n}”? Prvo proverite da je ta osoba sama poslala kod.', waiting: 'Feishu veza čeka odobrenje', 
    external: 'Spoljni AI (DeepSeek; šalju se nalozi, oprema i merenja bez ličnih podataka)', who: 'Feishu nalog …{a}, zahtev {x}', 
    link: 'Poveži Feishu', linked: 'Feishu povezan', unlink: 'Odveži Feishu', unlinkAsk: 'Prekinuti vašu Feishu vezu?', codeTitle: 'Povezivanje sa Feishu', codeText: 'U Feishu privatno pošaljite MICA botu sledeći red (važi {n} minuta, jednokratno):', cmd: 'poveži {code}', done: 'Poslato',
  },
  en: {
    title: 'Questions via Feishu', intro: 'Staff message the bot privately in Feishu and get answers with their own account permissions; in approved groups, mentioning the bot shows running status and anomaly counts. Off by default. The server needs outbound access to Feishu; no inbound port is opened.',
    how: 'How to set up', s1: 'On open.feishu.cn create a custom (self-built) app and add the Bot capability.', s2: 'Grant permissions im:message.p2p_msg:readonly (private messages), im:message.group_at_msg:readonly (mentions in groups) and im:message:send_as_bot (send as the app).', s3: 'Enter App ID and App Secret below, enable and save; the status should show “connected”.', s4: 'In Feishu “Events & callbacks” choose long connection and add the event im.message.receive_v1.', s5: 'Create and publish an app version. Then each person links their account on the “AI assistant” page.',
    s6: 'For groups: add the bot to the group, mention it once, then approve the group below and pick the plant.',
    groups: 'Groups ({n})', group: 'Group …{a}, requested {x}', plant: 'Plant', groupAsk: 'Approve group …{a}? Everyone in it will see running status and anomaly counts of “{p}”.', groupRemove: 'Remove', groupRemoveAsk: 'Remove group …{a}?', 
    secret: 'App Secret', keep: 'Saved; leave empty to keep', enable: 'Enabled', on: 'connected', off: 'not connected', disabled: 'disabled', error: 'connection error: {x}', last: 'Last message received: {x}', binds: 'Linked accounts ({n})', remove: 'Unlink', removeAsk: 'Remove the Feishu link of “{n}”?', note: 'Names, phone numbers, e-mail, IP addresses and the like are removed from answers sent to Feishu; the network register and company totals cannot be queried there and nothing can be changed. A link works only after you approve it below.',
    pending: 'awaiting approval', approve: 'Approve', approveAsk: 'Allow “{n}” to ask via Feishu? First check with them that they sent the code themselves.', waiting: 'Feishu link awaiting approval', 
    external: 'Allow external AI (DeepSeek; tasks, equipment and readings are sent, masked)', who: 'Feishu account …{a}, requested {x}', 
    link: 'Link Feishu', linked: 'Feishu linked', unlink: 'Unlink Feishu', unlinkAsk: 'Remove your Feishu link?', codeTitle: 'Link Feishu', codeText: 'In Feishu, send the MICA bot this line in a private chat (valid {n} minutes, once):', cmd: 'bind {code}', done: 'Sent it',
  },
}
