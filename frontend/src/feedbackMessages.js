// 意见反馈的三语文案。合并进 i18n.js 的 fb。
const zh = {
  title: '意见反馈', write: '写反馈', mine: '我的反馈', kind: { problem: '问题', suggestion: '建议' },
  phProblem: '遇到了什么问题？当时在做什么？', phSuggestion: '希望怎么改？', photos: '截图或照片（最多 {n} 张）', photoWait: '待提交',
  auto: '会自动附上当前页面、您的姓名和时间。', send: '提交', sent: '已提交，谢谢！处理进度在「我的反馈」里看', offline: '没有网络，内容还在，连上后再提交', tooMany: '最多 {n} 张图片',
  noneMine: '还没有提交过反馈', none: '没有反馈', loadFail: '没读到，请检查网络后重试', retry: '重试',
  status: { new: '待处理', doing: '处理中', done: '已解决', declined: '不处理' }, all: '全部', allKinds: '问题和建议',
  reply: '回复', replyHint: '提交的人能看到，会自动翻译。不想回复可以空着。', handle: '处理', handledBy: '{name} 处理于 {time}',
  device: { computer: '电脑', phone: '手机', app: 'App' }, more: '加载更多',
}
const sr = {
  title: 'Povratne informacije', write: 'Nova poruka', mine: 'Moje poruke', kind: { problem: 'Problem', suggestion: 'Predlog' },
  phProblem: 'Šta ne radi? Šta ste tada radili?', phSuggestion: 'Šta treba promeniti?', photos: 'Slike (najviše {n})', photoWait: 'Čeka slanje',
  auto: 'Automatski se dodaju trenutna strana, vaše ime i vreme.', send: 'Pošalji', sent: 'Poslato, hvala! Odgovor pratite pod „Moje poruke”', offline: 'Nema mreže. Tekst je sačuvan, pošaljite ga kad se veza vrati', tooMany: 'Najviše {n} slika',
  noneMine: 'Još niste poslali nijednu poruku', none: 'Nema poruka', loadFail: 'Učitavanje nije uspelo. Proverite mrežu i pokušajte ponovo', retry: 'Pokušaj ponovo',
  status: { new: 'Novo', doing: 'U obradi', done: 'Rešeno', declined: 'Odbijeno' }, all: 'Sve', allKinds: 'Problemi i predlozi',
  reply: 'Odgovor', replyHint: 'Vidi ga osoba koja je poslala poruku; prevodi se automatski. Može da ostane prazno.', handle: 'Obradi', handledBy: 'Obrada: {name}, {time}',
  device: { computer: 'Računar', phone: 'Telefon', app: 'App' }, more: 'Učitaj još',
}
const en = {
  title: 'Feedback', write: 'New feedback', mine: 'My feedback', kind: { problem: 'Problem', suggestion: 'Suggestion' },
  phProblem: 'What went wrong? What were you doing?', phSuggestion: 'What should change?', photos: 'Screenshots or photos (up to {n})', photoWait: 'Not sent yet',
  auto: 'The current page, your name and the time are added automatically.', send: 'Send', sent: 'Sent, thank you! Follow it under "My feedback"', offline: 'No network. Your text is kept; send it when you are back online', tooMany: 'Up to {n} pictures',
  noneMine: 'You have not sent any feedback yet', none: 'No feedback', loadFail: 'Could not load. Check the network and try again', retry: 'Try again',
  status: { new: 'New', doing: 'In progress', done: 'Solved', declined: 'Declined' }, all: 'All', allKinds: 'Problems and suggestions',
  reply: 'Reply', replyHint: 'The sender can see it; it is translated automatically. You can leave it empty.', handle: 'Handle', handledBy: 'Handled by {name}, {time}',
  device: { computer: 'Computer', phone: 'Phone', app: 'App' }, more: 'Load more',
}
export default { zh, sr, en }
