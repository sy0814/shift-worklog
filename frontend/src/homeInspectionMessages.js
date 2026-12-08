// Shared additions for home sections and reusable inspection checklists.
export default {
  zh: {
    common: { expandSection: '展开{title}', collapseSection: '收起{title}' },
    home: { systemAlerts: '系统提醒', viewPeople: '查看人员', todayHint: '选择倒班班组查看交接班；常白班等白班班组的任务合并在当天白班中。' },
    board: { previousDone: '上个班完成', previousDoneHint: '{date} · {shift}' },
    insp: {
      kinds: { ten_day: '每旬一次' },
      sum: { ten_day: '每月1、11、21日 {t}' },
      tenDayHint: '每月1、11、21日各检查一次，按下面的时间派发；不是从起算日期每隔10天。',
      subs: '固定检查子项（可选）',
      subsHint: '把重复检查的子项保存在这里，每个周期自动生成，可分别指定班组或人员。也可不填；修改只影响以后派发的项目，已派发记录保留。',
      openItemsHint: '适合LOTOTO等随机工作：每次派发一个可由当班补充小项目的项目。下方固定子项会每次带入，不填则生成空项目；整班没有子项时自动关闭为「本班无」。',
    },
  },
  sr: {
    common: { expandSection: 'Proširi: {title}', collapseSection: 'Skupi: {title}' },
    home: { systemAlerts: 'Sistemska upozorenja', viewPeople: 'Pregled radnika', todayHint: 'Izaberite smensku ekipu za primopredaju. Poslovi dnevnih ekipa prikazuju se zajedno sa prvom smenom tog dana.' },
    board: { previousDone: 'Završeno u prethodnoj smeni', previousDoneHint: '{date} · {shift}' },
    insp: {
      kinds: { ten_day: 'Tri puta mesečno' },
      sum: { ten_day: 'Svakog 1, 11. i 21. u mesecu u {t}' },
      tenDayHint: 'Obilazak je 1, 11. i 21. dana svakog meseca, u izabrano vreme. Nije razmak od 10 dana od početnog datuma.',
      subs: 'Stalne kontrolne stavke (opciono)',
      subsHint: 'Ovde sačuvajte stavke koje se ponavljaju. Svaki ciklus ih automatski pravi, uz izabranu ekipu ili radnika. Lista može biti prazna. Izmene važe samo za buduće dodele; postojeći zapisi ostaju.',
      openItemsHint: 'Za promenljive poslove kao LOTOTO: svaki put se pravi projekat u koji smena može da dodaje stavke. Stalne stavke ispod kopiraju se pri svakoj dodeli. Bez njih projekat počinje prazan; ako tokom smene nema stavki, zatvara se kao „Ništa u smeni”.',
    },
  },
  en: {
    common: { expandSection: 'Expand {title}', collapseSection: 'Collapse {title}' },
    home: { systemAlerts: 'System alerts', viewPeople: 'View people', todayHint: 'Select a rotating team to view handover. Day teams’ tasks are grouped with that day’s day shift.' },
    board: { previousDone: 'Done in previous shift', previousDoneHint: '{date} · {shift}' },
    insp: {
      kinds: { ten_day: 'Three times a month' },
      sum: { ten_day: 'On the 1st, 11th and 21st at {t}' },
      tenDayHint: 'Dispatch on the 1st, 11th and 21st of each month at the selected time. This is not an interval of 10 days from the start date.',
      subs: 'Fixed inspection items (optional)',
      subsHint: 'Save recurring items here to generate them each cycle, with an optional team or person for each. You can leave the list empty. Edits affect future dispatches only; existing records are kept.',
      openItemsHint: 'For variable work such as LOTOTO: each dispatch creates a project the shift can add items to. Fixed items below are copied each time. With no fixed items it starts empty; a shift with no items closes as “None this shift”.',
    },
  },
}
