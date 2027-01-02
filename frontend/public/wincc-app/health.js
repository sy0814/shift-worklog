'use strict';
/* ===== 智能分析：设备健康（试点）和异常记录 =====
   只看不控制；不调用 AI，不外发。判断在服务器（wincc/health.py），这里只显示和让人填结论。 */
(() => {
  const A = APP, { h, t } = A;
  Object.assign(TXT, {
    btTitle: ['回测和版本', 'Provera unazad i verzije', 'Backtest and versions'], btNote: ['用过去的数据比较现在的参数和想试的参数，只计算，不改任何记录。', 'Poredi sadašnje i probne parametre na prošlim podacima; ništa se ne menja.', 'Compares current and trial parameters on past data; nothing is changed.'],
    btSpan: ['回看范围', 'Period', 'Period'], btRun: ['回测', 'Proveri', 'Run backtest'], btNow: ['现在的参数', 'Sadašnji', 'Current'], btTry: ['试的参数', 'Probni', 'Trial'], btTotal: ['会提出几张卡', 'Broj kartica', 'Cards raised'], btSevere: ['其中明显异常', 'Od toga izraženih', 'Of which severe'], btCaught: ['已确认异常里查到', 'Pronađene potvrđene', 'Confirmed faults found'], btNoise: ['误报 / 正常变化里又报了', 'Ponovljene lažne uzbune', 'False alarms repeated'], btUnseen: ['没复核过的时段', 'Nepregledani periodi', 'Not yet reviewed'],
    btNoData: ['这段时间没有可判断的稳定运行数据', 'Nema podataka o stabilnom radu u ovom periodu', 'No stable running data in this period'], btNoReview: ['还没有复核结论可对照：卡的多少不能说明哪组参数更好。', 'Još nema pregledanih kartica: broj kartica ne govori koji su parametri bolji.', 'No reviewed cards yet: the number of cards alone does not show which parameters are better.'], btList: ['试的参数会提出的时段', 'Periodi sa probnim parametrima', 'Periods raised by trial parameters'],
    btVersions: ['参数版本', 'Verzije parametara', 'Parameter versions'], btUsing: ['在用', 'u upotrebi', 'in use'], btRestore: ['恢复这一版', 'Vrati ovu verziju', 'Restore'], btRestoreAsk: ['改用这组参数？没复核的卡会按它重新计算，复核过的不动。', 'Primeniti ove parametre? Nepregledane kartice se računaju ponovo.', 'Use these parameters? Unreviewed cards are recalculated; reviewed ones stay.'], btSave: ['改用试的参数', 'Primeni probne', 'Use trial parameters'], btFirst: ['最早的版本', 'Prva verzija', 'Earliest version'], btDefault: ['全部默认', 'sve podrazumevano', 'all defaults'],
    health: ['智能分析', 'Analiza', 'Analysis'], hlDevice: ['设备健康', 'Stanje opreme', 'Equipment health'], hlRecords: ['异常记录', 'Zapisi odstupanja', 'Anomaly records'],
    hlPick: ['设备', 'Oprema', 'Equipment'], hlAdd: ['添加试点设备…', 'Dodaj probnu opremu…', 'Add a pilot device…'], hlSet: ['设置', 'Podešavanja', 'Settings'], hlRecalc: ['重算最近 7 天', 'Preračunaj 7 dana', 'Recalculate 7 days'], hlRecalcDone: ['已重算', 'Preračunato', 'Recalculated'],
    hlNone: ['还没有试点设备。先在「设备台账 → 操作 → WinCC 测点」里给设备关联测点并标出运行信号。', 'Još nema probne opreme. Prvo u „Oprema → Radnje → WinCC tačke” povežite tačke i označite signal rada.', 'No pilot device yet. First link points to the equipment and mark the running signal under “Equipment → Actions → WinCC points”.'],
    hlOff: ['没有启用，打开「设置」后勾「启用」', 'Nije uključeno: u „Podešavanja” označite „Uključeno”', 'Off: open Settings and tick “Enabled”'], hlPaused: ['已暂停判断和基线更新', 'Procena i osnova su pauzirane', 'Checks and baseline are paused'], hlNoRun: ['没有运行信号，无法判断', 'Nema signala rada, procena nije moguća', 'No running signal, cannot check'],
    st_run: ['运行', 'Radi', 'Running'], st_stop: ['停机', 'Stoji', 'Stopped'], st_mixed: ['启停过渡', 'Pokretanje / zaustavljanje', 'Starting / stopping'], st_null: ['数据中断（不判停机）', 'Prekid podataka (nije zastoj)', 'No data (not a stop)'],
    hlDataAt: ['数据到', 'Podaci do', 'Data up to'], hlIssues: ['{x} 项数据有问题', 'Problema u podacima: {x}', 'Data issues: {x}'], hlNoIssues: ['数据质量正常', 'Kvalitet podataka u redu', 'Data quality fine'], hlStable: ['最近 24 小时稳定运行 {x} 小时', 'Stabilan rad u poslednja 24 h: {x} h', 'Steady running in the last 24 h: {x} h'],
    g_motor: ['主电机', 'Glavni motor', 'Main motor'], g_bearing: ['主轴承', 'Glavni ležajevi', 'Main bearings'], g_lub: ['润滑系统', 'Podmazivanje', 'Lubrication'], g_cool: ['冷却系统', 'Hlađenje', 'Cooling'], g_work: ['工况参考', 'Radni uslovi', 'Operating conditions'], g_state: ['状态信号', 'Signali stanja', 'State signals'],
    gs_normal: ['正常', 'Normalno', 'Normal'], gs_review: ['待复核', 'Za proveru', 'To review'], gs_abnormal: ['异常（已确认）', 'Odstupanje (potvrđeno)', 'Anomaly (confirmed)'], gs_nodata: ['数据不足', 'Nema dovoljno podataka', 'Not enough data'],
    hlOpen: ['待复核异常', 'Za proveru', 'To review'], hlNoOpen: ['没有待复核的异常', 'Nema odstupanja za proveru', 'Nothing to review'], hlReview: ['查看和复核', 'Pregledaj', 'Review'],
    r_bearing_temp: ['主轴承温度异常', 'Temperatura glavnih ležajeva odstupa', 'Main bearing temperature anomaly'], r_bearing_temp_high: ['主轴承温度持续偏高', 'Temperatura glavnih ležajeva trajno povišena', 'Main bearing temperature persistently high'], r_bearing_temp_diff: ['两端轴承温差扩大', 'Razlika temperatura ležajeva raste', 'Bearing temperature difference widening'],
    r_bearing_vib: ['磨机轴承振动增大', 'Vibracije ležajeva mlina rastu', 'Mill bearing vibration rising'], r_stator_temp: ['定子绕组温度异常', 'Temperatura namotaja statora odstupa', 'Stator winding temperature anomaly'], r_motor_temp: ['主电机轴承温度异常', 'Temperatura ležajeva motora odstupa', 'Motor bearing temperature anomaly'], r_motor_vib: ['主电机振动增大', 'Vibracije motora rastu', 'Motor vibration rising'], r_load: ['同等给矿下负载异常', 'Opterećenje odstupa pri istom dotoku', 'Load differs at the same feed'], r_lub: ['润滑系统异常', 'Odstupanje u podmazivanju', 'Lubrication anomaly'], r_cool: ['冷却系统异常', 'Odstupanje u hlađenju', 'Cooling anomaly'],
    a_bearing: ['核查温度测量、润滑、冷却及轴承实际状态，必要时安排专业检查。', 'Proverite merenje temperature, podmazivanje, hlađenje i stvarno stanje ležaja; po potrebi stručni pregled.', 'Check the temperature sensor, lubrication, cooling and the bearing itself; arrange a specialist inspection if needed.'],
    a_vib: ['核对测振仪表和安装，现场听测并检查紧固、对中和润滑；需要时做专业振动分析。', 'Proverite senzor vibracija i montažu, pritegnutost, saosnost i podmazivanje; po potrebi analiza vibracija.', 'Check the vibration sensor and mounting, tightness, alignment and lubrication; do a vibration analysis if needed.'],
    a_motor: ['核对测温元件，检查电机通风和冷却、负载及供电情况。', 'Proverite senzore, ventilaciju i hlađenje motora, opterećenje i napajanje.', 'Check the sensors, motor ventilation and cooling, load and power supply.'],
    a_load: ['核对给矿计量和功率测量，结合矿石性质、充填率和衬板、钢球情况分析。', 'Proverite merenje dotoka i snage, svojstva rude, punjenje, obloge i kugle.', 'Check feed and power measurement, ore properties, charge level, liners and balls.'],
    a_lub: ['核查油位、油温、滤芯压差、油泵运行和管路泄漏，核对压力仪表。', 'Proverite nivo i temperaturu ulja, filter, pumpe, curenja i manometre.', 'Check oil level and temperature, filter, pumps, leaks and pressure gauges.'],
    a_cool: ['核查冷却水阀门、过滤器、换热器和进出口温度测量。', 'Proverite ventile, filter, izmenjivač i merenje temperature vode.', 'Check cooling water valves, strainer, heat exchanger and temperature sensors.'],
    hlSuspect: ['疑似异常，待人工复核；尚不能确定故障原因。', 'Sumnja na odstupanje, potrebna provera; uzrok se još ne može utvrditi.', 'Suspected anomaly, to be reviewed; the cause cannot be determined yet.'],
    hlAdvice: ['建议', 'Preporuka', 'Advice'], hlEvidence: ['与同工况历史相比', 'u odnosu na istoriju pri istim uslovima', 'compared with history at similar conditions'], hlUp: ['偏高 {x}', 'više za {x}', '{x} higher'], hlDown: ['偏低 {x}', 'niže za {x}', '{x} lower'], hlRising: ['近三日连续上升', 'raste tri dana zaredom', 'rising three days in a row'], hlDaily: ['近几日中位数', 'Medijane poslednjih dana', 'Recent daily medians'], hlFor: ['超限 {x} 小时', 'van opsega {x} h', 'out of range {x} h'], hlStill: ['复核后仍在持续', 'i posle provere traje', 'still ongoing after review'], lv2: ['偏离大', 'veliko', 'large'], lv1: ['关注', 'pažnja', 'watch'],
    v_: ['待复核', 'Za proveru', 'To review'], v_real: ['真实异常', 'Stvarno odstupanje', 'Real anomaly'], v_false: ['误报', 'Lažna uzbuna', 'False alarm'], v_normal: ['正常工况变化', 'Normalna promena rada', 'Normal change'], v_unsure: ['证据不足', 'Nedovoljno dokaza', 'Not enough evidence'], v_sensor: ['仪表问题', 'Problem instrumenta', 'Instrument problem'],
    hlVerdictNote: ['「误报」「正常工况变化」的时段算进正常数据；其他结论和待复核的不算。', 'Periodi sa „Lažna uzbuna” i „Normalna promena” ulaze u normalne podatke; ostali ne.', 'Periods marked “False alarm” or “Normal change” count as normal data; others do not.'],
    hlCause: ['核实原因', 'Utvrđen uzrok', 'Verified cause'], hlAction: ['处理措施和执行情况', 'Preduzete mere', 'Action taken'], hlEffect: ['处理后效果', 'Efekat', 'Effect'], hlTask: ['关联工单', 'Povezani nalog', 'Work order'], hlNoTask: ['不关联', 'bez naloga', 'none'], hlReviewer: ['复核人', 'Pregledao', 'Reviewed by'], hlResult: ['复核结论', 'Zaključak', 'Conclusion'], hlNeedVerdict: ['请先选一个结论', 'Izaberite zaključak', 'Choose a conclusion first'],
    hlAlarms: ['期间的 WinCC 报警', 'WinCC alarmi u periodu', 'WinCC alarms in the period'], hlTasks: ['前后的任务', 'Nalozi oko tog perioda', 'Tasks around the period'], hlCards: ['本设备的经验卡', 'Kartice iskustva', 'Experience cards'], hlSame: ['同类异常的历史', 'Ranija ista odstupanja', 'Earlier cases of the same kind'], hlNothing: ['没有', 'nema', 'none'],
    hlValues: ['实时值和历史正常范围', 'Trenutne vrednosti i normalni opseg', 'Live values and normal range'], hlItem: ['项目', 'Stavka', 'Item'], hlNow: ['现在', 'Sada', 'Now'], hlHour: ['上一小时', 'Prethodni sat', 'Last hour'], hlRange: ['同工况正常范围', 'Normalni opseg', 'Normal range'], hlDev: ['偏差', 'Odstupanje', 'Deviation'], hlData: ['数据', 'Podaci', 'Data'], hlOk: ['正常', 'u redu', 'ok'], hlNoRange: ['样本不足', 'premalo uzoraka', 'too few samples'], hlOut: ['超量程，未采用', 'van opsega, ne koristi se', 'out of range, not used'], hlNotSet: ['未配置', 'Nije podešeno', 'Not set'], hlUnset: ['还没配置的项：{x}', 'Nepodešene stavke: {x}', 'Not configured: {x}'],
    hlFollow: ['跟画面', 'šema', 'screen'], hlFollowTip: ['空着 = 和画面上显示的数值用同一个倍率', 'Prazno = isti faktor kao za vrednost na šemi', 'Empty = same scale as the value shown on the screen'], q_scale: ['各画面倍率不一致，请填倍率', 'faktor nije isti na svim šemama, unesite ga', 'screens use different scales: enter one'], q_screen: ['倍率和画面不同', 'faktor nije kao na šemi', 'scale differs from the screen'],
    q_nodata: ['3 小时没数据', '3 h bez podataka', 'no data for 3 h'], q_stuck: ['数值卡住', 'vrednost stoji', 'value stuck'], q_range: ['超出量程，检查倍率和点位', 'van opsega: proverite faktor i tačku', 'out of range: check scale and point'], q_unit: ['单位和模板不一致', 'jedinica se ne slaže', 'unit differs'], q_name: ['备注未核对', 'komentar neproveren', 'comment unverified'], q_unlinked: ['点已停用或取消关联', 'tačka isključena ili odvojena', 'point disabled or unlinked'], q_unchecked: ['绑定未核对', 'veza neproverena', 'binding unverified'],
    d_stator_spread: ['定子各相温差', 'Razlika temperatura faza', 'Stator phase spread'], d_bearing_diff: ['两端轴承温差（进料 − 出料）', 'Razlika ležajeva (ulaz − izlaz)', 'Bearing difference (feed − discharge)'], d_motor_diff: ['电机两端温差（驱动 − 非驱动）', 'Razlika ležajeva motora', 'Motor bearing difference (DE − NDE)'], d_cool_dt: ['冷却水进出口温差', 'Razlika temperature vode (izlaz − ulaz)', 'Cooling water temperature rise'],
    d1: ['24 小时', '24 h', '24 h'], d7: ['7 天', '7 dana', '7 days'], d30: ['30 天', '30 dana', '30 days'], hlTrend: ['趋势', 'Trend', 'Trend'], hlBand: ['虚线 = 正常范围', 'isprekidano = normalni opseg', 'dashed = normal range'], hlLo: ['下限', 'donja', 'low'], hlHi: ['上限', 'gornja', 'high'],
    hlBases: ['基线版本', 'Verzije osnove', 'Baseline versions'], hlBaseNote: ['判断时取同工况的历史小时，默认滚动 30 天、不含最近 3 天。「固定」后一直用那一天以前的数据，直到取消固定。', 'Poredi se sa satima pri istim uslovima: poslednjih 30 dana bez poslednja 3. „Zaključaj” koristi podatke pre tog dana dok se ne otključa.', 'Compared with hours at similar conditions: the last 30 days excluding the latest 3. “Pin” keeps using data before that day until unpinned.'], hlPin: ['固定', 'Zaključaj', 'Pin'], hlUnpin: ['取消固定', 'Otključaj', 'Unpin'], hlPinned: ['已固定', 'Zaključano', 'Pinned'], hlUntil: ['截至', 'Do', 'Until'], hlSamples: ['样本小时', 'Sati uzoraka', 'Sample hours'], hlMedian: ['中位数', 'Medijana', 'Median'], hlMean: ['平均', 'Prosek', 'Mean'], hlStd: ['标准差', 'St. devijacija', 'Std dev'], hlShow: ['查看', 'Prikaži', 'Show'],
    hlEnabled: ['启用', 'Uključeno', 'Enabled'], hlPause: ['暂停判断和基线更新', 'Pauziraj procenu i osnovu', 'Pause checks and baseline'], hlAuto: ['按备注自动匹配', 'Poveži po komentarima', 'Match by comments'], hlAutoDone: ['匹配了 {x} 项，请逐项核对', 'Povezano stavki: {x}; proverite svaku', 'Matched {x} items, verify each'],
    hlSetNote: ['只能选这台设备已经关联的测点。模板是推荐项，现场没有的留空。倍率 = 读数乘多少才是工程值，空着就和画面上显示的一样。改了点位、倍率或参数，没复核过的异常卡会重算。', 'Biraju se samo tačke povezane sa ovom opremom. Ono čega nema ostavite prazno. Faktor = kojim se množi očitana vrednost; prazno = kao na šemi. Posle izmena neproverene kartice se računaju ponovo.', 'Only points linked to this equipment can be chosen. Leave missing items empty. Scale multiplies the raw reading; empty = as on the screen. Changing points, scale or parameters recalculates unreviewed cases.'],
    hlAddPoint: ['加测点…', 'Dodaj tačku…', 'Add point…'], hlScale: ['倍率', 'Faktor', 'Scale'], hlChecked: ['已核对', 'Provereno', 'Verified'], hlParams: ['判断参数（试点值，需现场确认；不代替厂家和 WinCC 保护限值）', 'Parametri procene (probni; ne zamenjuju zaštitne granice)', 'Check parameters (pilot values; they do not replace protection limits)'], hlBit: ['位', 'bit', 'bit'],
    p_min_samples: ['最少样本小时', 'Najmanje sati uzoraka', 'Minimum sample hours'], p_coverage: ['一小时最低覆盖率 %', 'Pokrivenost sata %', 'Hourly coverage %'], p_hold_hours: ['持续多少小时才报', 'Koliko sati mora trajati', 'Hours before a case'], p_gap_hours: ['相隔多少小时内并成一条', 'Spajanje u razmaku (h)', 'Merge within (h)'], p_window_days: ['历史天数', 'Dana istorije', 'History days'], p_lag_days: ['历史不含最近几天', 'Izostavi poslednjih dana', 'Exclude latest days'], p_temp_delta: ['温度偏高 ℃', 'Povišenje temperature ℃', 'Temperature rise ℃'], p_diff_delta: ['温差扩大 ℃', 'Razlika ℃', 'Difference ℃'], p_cool_delta: ['水温差变化 ℃', 'Razlika temperature vode ℃', 'Water ΔT change ℃'], p_vib_pct: ['振动增大 %', 'Porast vibracija %', 'Vibration increase %'], p_press_pct: ['压力 / 液位偏差 %', 'Pritisak / nivo %', 'Pressure / level %'], p_flow_pct: ['流量下降 %', 'Pad protoka %', 'Flow drop %'], p_load_pct: ['负载偏差 %', 'Odstupanje opterećenja %', 'Load deviation %'], p_power_tol: ['工况相近：功率 ±%', 'Slični uslovi: snaga ±%', 'Similar: power ±%'], p_speed_tol: ['工况相近：转速 ±%', 'Slični uslovi: brzina ±%', 'Similar: speed ±%'],
    hlTemplate: ['模板', 'Šablon', 'Template'], hlPickTpl: ['先选一个模板', 'Prvo izaberite šablon', 'Choose a template first'], hlTplNew: ['模板有新版本', 'Postoji nova verzija šablona', 'The template has a new version'], hlTplWarn: ['换了模板：点位要重新选（可以点「按备注自动匹配」）并核对；没复核过的异常卡按新模板重算，复核过的保留；固定的基线取消。', 'Promena šablona: tačke treba ponovo izabrati (npr. „Poveži po komentarima”) i proveriti; nepregledane kartice se računaju ponovo, pregledane ostaju; zaključana osnova se otključava.', 'Changing the template: points must be chosen again (e.g. “Match by comments”) and verified; unreviewed cards are recalculated, reviewed ones stay; the pinned baseline is released.'],
    hlTplRenew: ['更新到新版：标着未核对的项要重新核对。判断内容有变化时，没复核过的异常卡会重算，固定的基线会取消；只改了名称的不受影响。', 'Ažuriranje šablona: proverite stavke koje nisu označene. Ako se promenila procena, nepregledane kartice se računaju ponovo i zaključana osnova se otključava; promena samo naziva nema uticaja.', 'Updating the template: verify the unticked items. If judging has changed, unreviewed cards are recalculated and a pinned baseline is released; changing only names has no effect.'],
    hlAutoMany: ['符合的点超过 24 个，请自己选：{x}', 'Više od 24 odgovarajuće tačke, izaberite ručno: {x}', 'More than 24 matching points, choose by hand: {x}'],
    hlLimits: ['超过多少算异常（试点值，需现场确认）', 'Granice odstupanja (probne vrednosti)', 'Limits (pilot values, confirm on site)'], hlHigh: ['{x}持续偏高', '{x}: trajno povišeno', '{x} persistently high'], hlLow: ['{x}持续偏低', '{x}: trajno sniženo', '{x} persistently low'], hlMore: ['再显示一些（还有 {x} 条）', 'Prikaži još (preostalo {x})', 'Show more ({x} left)'],
    a_drive: ['核查减速机油位、油温、冷却和齿轮、轴承状态，检查联轴器和对中。', 'Proverite nivo i temperaturu ulja, hlađenje, zupčanike, ležajeve i spojnicu.', 'Check gearbox oil level and temperature, cooling, gears, bearings and coupling alignment.'], a_hyd: ['核查液压站压力、油位、油温、泄漏和阀门动作，核对压力仪表。', 'Proverite pritisak, nivo i temperaturu ulja, curenja, ventile i manometre.', 'Check hydraulic pressure, oil level and temperature, leaks, valves and gauges.'], a_work: ['核对仪表和现场工况，再看设备本身。', 'Proverite instrumente i radne uslove, zatim opremu.', 'Check the instruments and operating conditions, then the equipment itself.'], a_process: ['核对仪表和现场工艺条件（流量、浓度、阀门、堵塞、磨损），再看设备本身。', 'Proverite instrumente i procesne uslove (protok, gustina, ventili, začepljenje, habanje), zatim opremu.', 'Check the instruments and process conditions (flow, density, valves, blockage, wear), then the equipment itself.'],
    hlAllVerdicts: ['全部结论', 'Svi zaključci', 'All conclusions'], hlNoRecords: ['还没有记录', 'Još nema zapisa', 'No records yet'], hlWhen: ['时间', 'Vreme', 'Time'], hlWhat: ['异常', 'Odstupanje', 'Anomaly'],
  });

  let M = null, current = null, tab = 'device', chartDays = 1, shown = null;
  const say = o => o ? (o[A.code()] || o.zh || o.en || o.sr || '') : '';
  /** 中文用全角标点，塞语和英语用半角 */
  const zh = () => A.code() === 'zh', lead = x => x + (zh() ? '：' : ': '), paren = x => zh() ? `（${x}）` : ` (${x})`;
  const num = (v, d) => v == null ? '—' : v.toLocaleString(A.locale(), { maximumFractionDigits: d ?? (Math.abs(v) >= 100 ? 0 : Math.abs(v) >= 10 ? 1 : 2) });
  /** 各设备的模板不一样：量的名称、单位以这台设备的 metrics 为准；异常卡用卡上记下的，没有记的是球磨机 */
  const nameOf = m => m.names && say(m.names) || t('d_' + m.key);
  const vu = (v, m) => v == null ? '—' : `${num(v)} ${m?.unit || ''}`.trim();
  const sigOf = s => { if (s.names) return { ...s, key: s.series }; const x = M.slots.find(y => y.key === s.series); return { key: s.series, names: x?.names, unit: x ? x.unit : '℃' }; };
  /** 通用模板的规则没有固定标题：量的名称 + 偏高 / 偏低 */
  const sigTitle = (names, dev) => t(dev < 0 ? 'hlLow' : 'hlHigh', { x: say(names) });
  const when = ms => new Date(ms).toLocaleString(A.locale(), { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false });
  const kindOf = c => c.rule === 'bearing_temp' ? (c.evidence.signals[0].series === 'bearing_diff' ? 'bearing_temp_diff' : 'bearing_temp_high') : c.rule;
  const title = c => { const s = c.evidence.signals[0]; return s.names ? sigTitle(s.names, s.dev) : t('r_' + kindOf(c)); };
  const advice = c => t({ bearing_temp: 'a_bearing', bearing_vib: 'a_vib', motor_vib: 'a_vib', stator_temp: 'a_motor', motor_temp: 'a_motor', load: 'a_load', lub: 'a_lub', cool: 'a_cool' }[c.rule] || (c.evidence.signals[0].unit === 'mm/s' ? 'a_vib' : 'a_' + c.grp));
  const evidence = c => {
    const s = c.evidence.signals;
    return h('ul', { class: 'hlEv' }, s.map(x => { const m = sigOf(x); return h('li', {}, `${lead(nameOf(m))}${vu(x.value, m)}${zh() ? '，' : '; '}${t('hlEvidence')} ${t(x.dev >= 0 ? 'hlUp' : 'hlDown', { x: vu(Math.abs(x.dev), m) })}${paren(`${t('hlRange')} ${num(x.p5)} ~ ${vu(x.p95, m)}`)}`); }),
      h('li', {}, [t('hlFor', { x: c.evidence.hours }), c.evidence.rising && t('hlRising'), c.evidence.daily.length > 1 && `${t('hlDaily')} ${c.evidence.daily.map(v => num(v)).join(' → ')}`].filter(Boolean).join(zh() ? '；' : '; ')));
  };
  const pill = (text, cls) => h('span', { class: 'pill ' + (cls || '') }, text);
  const vpill = c => pill(t('v_' + c.verdict), c.verdict === '' ? 'warnP' : c.verdict === 'real' ? 'badP' : '');

  /** 在 canvas 上画一项的曲线；lo / hi 是正常范围 */
  function curve(m, got, lo, hi) {
    const cv = h('canvas', { class: 'hlChart', role: 'img', 'aria-label': nameOf(m) });
    const times = got.t, view = { start: times[0], end: times.at(-1) || times[0] + 1, hover: null };
    const lane = { canvas: cv, series: { t: times, avg: got.avg, min: [], max: [] }, lo, hi, loName: t('hlLo'), hiName: t('hlHi'), fmt: v => vu(v, m), empty: t('noData') };
    const tip = h('span', { class: 'muted hlTip' });
    const draw = () => CHART.draw(lane, view, A.locale());
    cv.onmousemove = e => { view.hover = CHART.timeAt(cv, e, view); const i = CHART.near(times, view.hover); tip.textContent = `${when(times[i])} · ${vu(got.avg[i], m)}`; draw(); };
    cv.onmouseleave = () => { view.hover = null; tip.textContent = ''; draw(); };
    new ResizeObserver(draw).observe(cv);
    return h('div', { class: 'hlCurve' }, h('div', { class: 'row' }, h('b', { class: 'grow' }, `${nameOf(m)}${m.unit ? paren(m.unit) : ''}`), tip), cv);
  }

  /* ---- 复核一张卡 ---- */
  async function openCase(id, done) {
    const d = await A.call('/health/cases/' + id), c = d.case, edit = A.meta.can_edit;
    let verdict = c.verdict;
    const verdicts = h('div', { class: 'row', role: 'group', 'aria-label': t('hlResult') }, ['real', 'false', 'normal', 'unsure', 'sensor'].map(v => h('button', { type: 'button', disabled: !edit, 'data-v': v, 'aria-pressed': String(verdict === v), class: verdict === v ? 'primary' : '', onclick: () => { verdict = verdict === v ? '' : v; for (const b of verdicts.children) { const on = b.dataset.v === verdict; b.className = on ? 'primary' : ''; b.setAttribute('aria-pressed', String(on)); } } }, t('v_' + v))));
    const area = (key, text) => { const x = h('textarea', { rows: 2, maxLength: 2000, disabled: !edit, value: c[key] }); return [h('label', { class: 'hlField' }, h('span', {}, t(text)), x), x]; };
    const [causeL, cause] = area('cause', 'hlCause'), [actL, action] = area('action', 'hlAction'), [effL, effect] = area('effect', 'hlEffect');
    const taskText = x => `${x.date} · ${say(x.text).slice(0, 40)}`;
    const task = h('select', { disabled: !edit }, h('option', { value: '' }, t('hlNoTask')), d.tasks.map(x => h('option', { value: x.id }, taskText(x))), c.task_id && !d.tasks.some(x => x.id === c.task_id) && h('option', { value: c.task_id }, '#' + c.task_id));
    task.value = c.task_id || '';
    const list = (key, items) => h('details', {}, h('summary', {}, `${t(key)}${paren(items.length)}`), items.length ? h('ul', { class: 'hlEv' }, items.map(x => h('li', {}, x))) : h('p', { class: 'muted' }, t('hlNothing')));
    const body = h('div', { class: 'hlCase' },
      h('p', {}, `${when(c.start)} – ${when(c.end)}`, c.last_seen > c.end && c.verdict ? ` · ${t('hlStill')} → ${when(c.last_seen)}` : ''),
      h('p', { class: 'hlWarn' }, t('hlSuspect')), evidence(c), h('p', {}, h('b', {}, lead(t('hlAdvice'))), advice(c)),
      d.curves.map(x => curve(sigOf(c.evidence.signals.find(s => s.series === x.series) || { series: x.series }), x, x.lo, x.hi)), h('p', { class: 'muted' }, t('hlBand')),
      list('hlAlarms', d.alarms.map(a => `${when(a.at)} · ${say(a.point) || a.item_id}${a.value == null ? '' : ' · ' + num(a.value)}`)),
      list('hlTasks', d.tasks.map(taskText)),
      list('hlCards', d.cards.map(x => [x.date, ...['phenomenon', 'cause', 'action', 'result'].map(k => { const f = x.fields?.[k]; return typeof f === 'string' ? f : f?.[A.code()] || f?.zh || f?.sr || f?.en; })].filter(Boolean).join(' · '))),
      list('hlSame', d.history.map(x => `${when(x.start)} · ${t('v_' + x.verdict)}`)),
      h('h3', {}, t('hlResult')), verdicts, h('p', { class: 'muted' }, t('hlVerdictNote')), causeL, actL, effL,
      h('label', { class: 'hlField' }, h('span', {}, t('hlTask')), task), c.reviewer && h('p', { class: 'muted' }, `${lead(t('hlReviewer'))}${c.reviewer} · ${when(c.reviewed_at * 1000)}`));
    const dlg = A.dialog(title(c), body, [[t('cancel'), '', null], ...(edit ? [[t('save'), 'primary', async () => {
      if (!verdict && !c.verdict) { A.toast(t('hlNeedVerdict')); return false; }
      await A.call('/health/cases/' + id, { method: 'POST', body: { verdict, cause: cause.value.trim(), action: action.value.trim(), effect: effect.value.trim(), task_id: task.value ? +task.value : null, seen: c.verdict } });
      A.toast(t('saved')); done();
    }]] : [])]);
    dlg.classList.add('wide');
  }

  /* ---- 设置：模板项绑测点、参数 ---- */
  /** 判断口径：限值（通用模板）和参数的输入框，空着 = 用默认。get() 取出来；有填错的就打开那一栏、抛错 */
  function rules(metrics, specs, limits, params) {
    const lim = {}, par = {}, judged = metrics.filter(m => m.judge), box = (o, k, v, more) => { o[k] = v; return A.number(v, n => { o[k] = n; }, more); };
    const limitBox = judged.length > 0 && h('div', { class: 'hlParams' }, judged.map(m => h('label', {}, h('span', {}, `${nameOf(m)} · ${t('j_' + m.judge)}${m.judge.endsWith('_pct') || !m.unit ? '' : ' ' + m.unit}`), box(lim, m.key, limits?.[m.key] ?? m.default_limit, { min: 0.000001, max: 1e9 }))));
    const paramBox = h('div', { class: 'hlParams' }, Object.entries(specs).map(([k, v]) => h('label', {}, h('span', {}, t('p_' + k)), box(par, k, params?.[k] ?? v.default, { min: v.min, max: v.max, int: Number.isInteger(v.default) && !['temp_delta', 'diff_delta', 'cool_delta'].includes(k) }))));
    return { limitBox, paramBox, get: () => {
      for (const i of [limitBox, paramBox].filter(Boolean).flatMap(x => [...x.querySelectorAll('input')])) { i.onchange(); if (!i.checkValidity()) { const d = i.closest('details'); if (d) d.open = true; i.reportValidity(); throw Error(t('badNumber')); } }
      return { params: Object.fromEntries(Object.keys(specs).map(k => [k, par[k] ?? specs[k].default])), limits: Object.fromEntries(judged.filter(m => lim[m.key] != null && lim[m.key] !== m.default_limit).map(m => [m.key, lim[m.key]])) };
    } };
  }
  /** renew = 直接带出模板的新版本 */
  async function openSettings(d, done, renew) {
    const setup = d.setup || { rev: 0, enabled: true, paused: false, slots: {}, params: {}, limits: {}, baseline_until: null };
    const templates = (await A.lib.list('template')).items, now = setup.template?.ref;
    let T = { metrics: d.metrics, specs: d.param_specs, suggest: d.suggest, pick: null }, form = null; // pick：换成的模板 {ref, content_rev}，空 = 不换
    let slots = {}; for (const [k, v] of Object.entries(setup.slots)) slots[k] = { points: [...v.points], scale: v.scale ?? 1, auto: !!v.auto, checked: !!v.checked, bit: v.bit };
    const byId = new Map(d.points.map(p => [p.id, p])), pname = p => say(p.names) ? say(p.names) + paren(p.item_id) : p.item_id;
    const enabled = h('input', { type: 'checkbox', checked: setup.enabled }), paused = h('input', { type: 'checkbox', checked: setup.paused });
    /* 倍率空着 = 跟着画面走；画面上只有一个说法时写出来是多少 */
    const follow = (s, v) => { const low = (s.unit || '').toLowerCase().replace(/\s/g, ''), u = { '°c': '℃', 'r/min': 'rpm', 'm3/h': 'm³/h' }[low] || low, all = v.points.map(i => (byId.get(i)?.screen || []).filter(x => !x[1] || !u || x[1] === u).map(x => x[0])), got = new Set(all.flat()); return t('hlFollow') + (got.size === 1 && all.every(x => x.length) ? ` ×${[...got][0].toLocaleString(A.locale(), { maximumFractionDigits: 9 })}` : ''); };
    const box = h('div');
    const pickTpl = h('select', { 'aria-label': t('hlTemplate'), onchange: () => change(pickTpl.value).catch(A.fail) }, !now && h('option', { value: '' }, t('hlPickTpl')), now && !templates.some(x => x.ref === now) && h('option', { value: now }, say(setup.template.names)), templates.map(x => h('option', { value: x.ref }, say(x.names))));
    pickTpl.value = now || '';
    // 每个模板各留一份没保存的内容：换过去再换回来，原来的点位、核对和参数都还在。不同模板的同名项不一定是同一个量，不带过去
    let asked = 0, busy = false; const drafts = new Map(), keyNow = () => T.pick?.ref || now || '';
    const same = (a, b) => ['kind', 'unit', 'multi', 'pick', 'judge', 'default_limit', 'tol'].every(k => a[k] === b[k]);
    async function change(ref, update) {
      const mine = ++asked; if (form) drafts.set(keyNow(), { T, slots, form });
      const old = !update && drafts.get(ref); if (old) { busy = false; ({ T, slots, form } = old); show(); return; }
      busy = true;
      try {
        const r = await A.call(`/health/${d.equipment_id}/template?ref=${encodeURIComponent(ref)}`); if (mine !== asked) return;
        T = { metrics: r.metrics, specs: r.param_specs, suggest: r.suggest, pick: { ref: r.template.ref, content_rev: r.template.content_rev } };
        if (!update) { slots = {}; form = rules(T.metrics, T.specs, {}, setup.params); /* 持续时间、覆盖率这些是这台设备的，照旧 */ } else {
          // 同一个模板更新：判断没变的项照旧；变了的要重新核对，限值换成新模板的
          const before = new Map(d.metrics.map(m => [m.key, m])), kept = {};
          for (const m of T.metrics) { const was = before.get(m.key), v = slots[m.key]; if (!v || !was || m.derived || (was.kind === 'bool') !== (m.kind === 'bool')) continue; kept[m.key] = { ...v, points: m.multi ? v.points : v.points.slice(0, 1), checked: v.checked && same(was, m) }; }
          slots = kept; form = rules(T.metrics, T.specs, Object.fromEntries(Object.entries(setup.limits).filter(([k]) => { const m = T.metrics.find(x => x.key === k), was = before.get(k); return m && was && m.judge === was.judge && m.unit === was.unit && m.kind === was.kind; })), setup.params);
        }
        show();
      } catch (e) { if (mine !== asked) return; pickTpl.value = keyNow(); throw e; } finally { if (mine === asked) busy = false; }
    }
    const show = () => { ruleBox.replaceChildren(...[form.limitBox && h('details', {}, h('summary', {}, t('hlLimits')), form.limitBox), h('details', {}, h('summary', {}, t('hlParams')), form.paramBox)].filter(Boolean)); tplNote.textContent = !T.pick || !d.setup ? '' : t(T.pick.ref === now ? 'hlTplRenew' : 'hlTplWarn'); draw(true); };
    const fitting = (m, p) => !!p && (m.kind === 'bool' ? p.kind === 'bool' : !['bool', 'string'].includes(p.kind));
    const ruleBox = h('div'), tplNote = h('p', { class: 'hlWarn tplNote' });
    /** again = 点位整批变过，有点的分组重新展开 */
    const draw = again => {
      const used = new Set(Object.values(slots).flatMap(v => v.points)), open = new Map(again ? [] : [...box.querySelectorAll('.hlGroup')].map(x => [x.dataset.g, x.open])), items = now || T.pick ? T.metrics.filter(m => !m.derived) : [];
      box.replaceChildren(...[...new Set(items.map(m => m.group))].map(g => h('details', { class: 'hlGroup', 'data-g': g, open: open.get(g) ?? items.some(s => s.group === g && slots[s.key]?.points.length) }, h('summary', {}, A.lib.group(g, (T.pick?.ref || now) === 'b:ballmill')),
        items.filter(s => s.group === g).map(s => {
          const v = slots[s.key] ||= { points: [], scale: 1, auto: true, checked: false };
          const fits = d.points.filter(p => !used.has(p.id) && fitting(s, p));
          const add = fits.length && (s.multi || !v.points.length) ? h('select', { 'aria-label': `${nameOf(s)} · ${t('hlAddPoint')}`, onchange: e => { if (e.target.value) { v.points.push(+e.target.value); v.checked = false; draw(); } } }, h('option', { value: '' }, t('hlAddPoint')), fits.map(p => h('option', { value: p.id }, pname(p)))) : null;
          return h('div', { class: 'hlSlot' }, h('div', { class: 'hlSlotName' }, nameOf(s), s.unit && h('small', {}, ` ${s.unit}`)),
            h('div', { class: 'chips' }, v.points.map(i => h('span', { class: 'chip' }, byId.has(i) ? pname(byId.get(i)) : '#' + i, h('button', { type: 'button', 'aria-label': t('unbind'), onclick: () => { v.points = v.points.filter(x => x !== i); v.checked = false; draw(); } }, '×'))), add, !v.points.length && !add && h('span', { class: 'muted' }, t('hlNotSet'))),
            h('div', { class: 'hlSlotOpts' }, v.points.length ? [s.kind !== 'bool' && h('label', { class: 'check' }, t('hlScale'), h('input', { type: 'number', step: 'any', min: '0.000001', class: 'hlNum hlScale', value: v.auto ? '' : v.scale, placeholder: follow(s, v), title: t('hlFollowTip'), onchange: e => { const x = e.target; if (x.validity.badInput || x.value !== '' && !(+x.value > 0)) { A.toast(t('badNumber')); draw(); return; } v.auto = x.value === ''; v.scale = v.auto ? 1 : +e.target.value; v.checked = false; draw(); } })),
              h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: v.checked, onchange: e => { v.checked = e.target.checked; } }), t('hlChecked'))] : null));
        }))));
    };
    const auto = () => { if (busy) return; const used = new Set(Object.values(slots).flatMap(v => v.points)); let n = 0; const left = []; for (const [k, ids] of Object.entries(T.suggest)) { if (slots[k]?.points.length) continue; const m = T.metrics.find(x => x.key === k), free = ids.filter(i => !used.has(i) && fitting(m, byId.get(i))); if (!free.length) continue; if (!m.multi) free.splice(1); else if (free.length > 24) { left.push(nameOf(m)); continue; } /* 太多：只取一部分会漏掉最高的那个点，让人自己选 */ slots[k] = { points: free, scale: 1, auto: true, checked: false }; free.forEach(i => used.add(i)); n++; } draw(true); A.toast(t('hlAutoDone', { x: n }) + (left.length ? '\n' + t('hlAutoMany', { x: left.join(', ') }) : ''), left.length ? 10000 : 5000); };
    form = rules(T.metrics, T.specs, setup.limits, setup.params); show(); if (renew) await change(now, true);
    const body = h('div', {}, h('div', { class: 'row gap' }, h('label', { class: 'check' }, enabled, t('hlEnabled')), h('label', { class: 'check' }, paused, t('hlPause')), h('span', { class: 'grow' }), h('button', { type: 'button', onclick: auto }, t('hlAuto'))), h('label', { class: 'row gap' }, h('b', {}, t('hlTemplate')), pickTpl), tplNote, h('p', { class: 'muted' }, t('hlSetNote')), box, ruleBox);
    A.dialog(`${t('hlSet')} · ${d.code} ${say(d.names)}`, body, [[t('cancel'), '', null], [t('save'), 'primary', async () => {
      if (busy) { A.toast(t('loading')); return false; }
      if (!now && !T.pick) { A.toast(t('hlPickTpl')); return false; }
      const out = {}; for (const [k, v] of Object.entries(slots)) if (v.points.length) out[k] = { points: v.points, scale: v.scale, auto: v.auto, checked: v.checked, ...(v.bit != null ? { bit: v.bit } : {}) };
      await A.call('/health/' + d.equipment_id, { method: 'PUT', slow: true, body: { rev: setup.rev, enabled: enabled.checked, paused: paused.checked, slots: out, baseline_until: T.pick && T.pick.ref !== now ? null : setup.baseline_until, // 更新模板时判断有没有变由服务器看，变了会自己取消
         template: T.pick, ...form.get() } });
      A.toast(t('saved')); done();
    }]]).classList.add('wide');
  }

  /* ---- 回测和参数版本 ---- */
  function openBacktest(d, done) {
    const setup = d.setup, form = rules(d.metrics, d.param_specs, setup.limits, setup.params), result = h('div');
    const span = h('select', { 'aria-label': t('btSpan') }, [7, 30, 90].map(n => h('option', { value: n, selected: n === 30 }, t('pcDays', { x: n }))));
    const save = async p => { await A.call('/health/' + d.equipment_id, { method: 'PUT', slow: true, body: { rev: setup.rev, enabled: setup.enabled, paused: setup.paused, slots: setup.slots, baseline_until: setup.baseline_until, ...p } }); A.toast(t('saved')); done(); };
    const run = h('button', { type: 'button', class: 'primary', onclick: async () => {
      run.disabled = true; result.replaceChildren(h('p', { class: 'muted' }, t('loading')));
      try {
        const got = await A.call(`/health/${d.equipment_id}/backtest`, { method: 'POST', slow: true, body: { days: +span.value, ...form.get() } });
        const a = got.current, b = got.candidate, ratio = (x, n) => n ? `${x} / ${n}` : '—';
        const rows = [['btTotal', a.total, b.total], ['btSevere', a.severe, b.severe], ['btCaught', ratio(a.caught, a.real), ratio(b.caught, b.real)], ['btNoise', ratio(a.noise, a.noise_cases), ratio(b.noise, b.noise_cases)], ['btUnseen', a.unseen, b.unseen]];
        result.replaceChildren(...[h('div', { class: 'hlScroll' }, h('table', {}, h('thead', {}, h('tr', {}, h('th', {}), h('th', {}, t('btNow')), h('th', {}, t('btTry')))), h('tbody', {}, rows.map(r => h('tr', {}, h('td', {}, t(r[0])), h('td', { class: 'num' }, r[1]), h('td', { class: 'num' }, r[2])))))),
          !a.stable && h('p', { class: 'hlWarn' }, t('btNoData')), !a.real && !a.noise_cases && h('p', { class: 'muted' }, t('btNoReview')),
          b.items.length > 0 && h('details', {}, h('summary', {}, t('btList')), b.items.map(x => h('p', {}, `${x.signal ? say(x.signal.names) : t('r_' + x.rule)} · ${t('lv' + x.level)} · ${when(x.start)} – ${when(x.end)}`)))].filter(Boolean));
      } catch (e) { result.replaceChildren(); A.fail(e); } finally { run.disabled = false; }
    } }, t('btRun'));
    const S = d.param_specs, lims = v => Object.entries(v.limits || {}).filter(([k]) => d.metrics.some(m => m.key === k));
    const diff = v => { const list = [...Object.keys(S).filter(k => v.params[k] !== S[k].default).map(k => `${t('p_' + k)} ${v.params[k]}`), ...lims(v).map(([k, x]) => `${nameOf(d.metrics.find(m => m.key === k))} ${x}`)]; return list.join('; ') || t('btDefault'); };
    const same = v => Object.keys(S).every(k => v.params[k] === setup.params[k]) && JSON.stringify(lims(v).sort()) === JSON.stringify(lims(setup).sort());
    const versions = h('details', {}, h('summary', {}, t('btVersions') + paren(setup.versions.length)), setup.versions.map(v => h('div', { class: 'hlVersion' }, h('span', { class: 'grow' }, h('b', {}, v.at ? when(v.at) : t('btFirst')), v.by ? ` · ${v.by}` : '', h('small', {}, diff(v))),
      same(v) ? h('span', { class: 'muted' }, t('btUsing')) : h('button', { type: 'button', onclick: async () => { if (!await A.ask(t('btRestoreAsk'), t('btRestore'))) return; try { await save({ params: v.params, limits: v.limits || {} }); dlg.close(); } catch (e) { A.fail(e); } } }, t('btRestore')))));
    const dlg = A.dialog(`${t('btTitle')} · ${d.code} ${say(d.names)}`, h('div', {}, h('p', { class: 'muted' }, t('btNote')), form.limitBox, form.paramBox, h('div', { class: 'row gap' }, span, run), result, versions), [[t('cancel'), '', null], [t('btSave'), '', async () => {
      if (!await A.ask(t('btRestoreAsk'), t('btSave'))) return false;
      await save(form.get());
    }]]);
    dlg.classList.add('wide');
  }

  /* ---- 设备健康页 ---- */
  async function device(box, here) {
    if (!current || !(M.items.some(x => x.equipment_id === current) || M.candidates.some(x => x.equipment_id === current))) current = (M.items.find(x => x.enabled) || M.items[0])?.equipment_id ?? null;
    const head = h('div', { class: 'row gap' }), main = h('div');
    const pick = h('select', { 'aria-label': t('hlPick'), onchange: () => { current = +pick.value; load(); } }, M.items.map(x => h('option', { value: x.equipment_id }, `${x.code} ${say(x.names)}${x.pending ? ` · ${t('gs_review')} ${x.pending}` : ''}`)));
    const add = M.candidates.length > 0 && h('select', { 'aria-label': t('hlAdd'), onchange: () => { const id = +add.value; add.value = ''; if (id) A.call('/health/' + id).then(d => openSettings(d, async () => { current = id; await A.go('health'); })).catch(A.fail); } }, h('option', { value: '' }, t('hlAdd')), M.candidates.map(x => h('option', { value: x.equipment_id }, `${x.code} ${say(x.names)}`)));
    box.replaceChildren(head, main);
    const bar = (...extra) => head.replaceChildren(...[M.items.length > 0 && pick, ...extra, h('span', { class: 'grow' }), add].filter(Boolean));
    let turn = 0;
    async function load() {
      const mine = ++turn, ok = () => here() && mine === turn && box.isConnected;
      if (!current) { bar(); main.replaceChildren(h('div', { class: 'empty' }, t('hlNone'))); return; }
      pick.value = current;
      const d = await A.call('/health/' + current, { slow: true }); if (!ok()) return; const settings = renew => openSettings(d, () => load().catch(A.fail), renew).catch(A.fail);
      shown = d;
      bar(d.can_edit && d.setup && h('button', { onclick: () => settings() }, t('hlSet')),
        d.can_edit && d.setup && h('button', { onclick: () => openBacktest(d, () => load().catch(A.fail)) }, t('btTitle')),
        d.can_edit && d.setup?.enabled && !d.setup.paused && h('button', { onclick: async e => { const b = e.currentTarget; b.disabled = true; try { await A.call(`/health/${current}/recompute`, { method: 'POST', slow: true }); A.toast(t('hlRecalcDone')); await load(); } catch (x) { A.fail(x); b.disabled = false; } } }, t('hlRecalc')));
      if (!d.setup) { main.replaceChildren(h('div', { class: 'empty' }, t('hlNone'))); return; }
      const bad = d.quality.filter(q => q.issues.some(x => x !== 'name'));
      const notice = !d.signals.run.length ? t('hlNoRun') : !d.setup.enabled ? t('hlOff') : d.setup.paused ? t('hlPaused') : '';
      const stale = d.template_status === 'newer', status = h('div', { class: 'row gap hlState' }, h('span', { class: 'muted' }, `${lead(t('hlTemplate'))}${say(d.setup.template.names)}`), stale && h('span', { class: 'hlWarn' }, t('hlTplNew')), stale && d.can_edit && h('button', { onclick: () => settings(true) }, t('tpUpdate')), pill(t('st_' + d.state), d.state === 'run' ? 'good' : d.state == null ? 'warnP' : ''), h('span', {}, `${t('hlDataAt')} ${when(d.hour + 3600000)}`), h('span', {}, t('hlStable', { x: d.stable_day })), h('span', { class: bad.length ? 'hlWarn' : 'muted' }, bad.length ? t('hlIssues', { x: bad.length }) : t('hlNoIssues')));
      const groups = h('div', { class: 'hlCards' }, d.group_order.filter(g => d.groups[g]).map(g => [g, d.groups[g]]).map(([g, s]) => h('div', { class: 'hlStat ' + s }, h('span', {}, A.lib.group(g, d.setup.template.ref === 'b:ballmill')), h('b', {}, t('gs_' + s)))));
      const open = d.cases.filter(c => !c.verdict), reload = () => load().catch(A.fail);
      const cards = h('section', {}, h('h2', {}, t('hlOpen') + paren(open.length)), open.length ? open.map(c => h('div', { class: 'card hlOpenCard' }, h('div', { class: 'row' }, h('b', { class: 'grow' }, title(c)), pill(t('lv' + c.level), c.level === 2 ? 'badP' : 'warnP'), h('span', { class: 'muted' }, `${when(c.start)} – ${when(c.last_seen)}`)),
        evidence(c), h('p', {}, h('b', {}, lead(t('hlAdvice'))), advice(c)), h('div', { class: 'row' }, h('span', { class: 'hlWarn grow' }, t('hlSuspect')), h('button', { class: 'primary', onclick: () => openCase(c.id, reload).catch(A.fail) }, t('hlReview'))))) : h('p', { class: 'muted' }, t('hlNoOpen')));
      main.replaceChildren(...[notice && h('p', { class: 'hlWarn' }, notice), status, groups, cards, values(d), baselines(d, reload)].filter(Boolean));
      A.onLive(); }
    A.onLive = () => { if (!shown) return; for (const cell of main.querySelectorAll('[data-live]')) { const v = shown.setup.slots[cell.dataset.live]; if (!v) continue; const got = v.points.filter(i => shown.points.some(p => p.id === i)) /* 取消关联的不算 */.map(i => A.now(i)); const fresh = got.filter(x => x.fresh); const m = shown.metrics.find(x => x.key === cell.dataset.live), bool = m.kind === 'bool';
      cell.textContent = !fresh.length || shown.setup.scales?.[cell.dataset.live] === null ? '—' : bool ? t(fresh.some(x => x.v >= .5) ? 'onT' : 'offT') : vu(Math[m.pick === 'min' ? 'min' : 'max'](...fresh.map(x => x.v * (shown.setup.scales?.[cell.dataset.live] ?? v.scale))), m); } };
    await load();
  }

  function values(d) {
    const now = new Map(d.now.map(x => [x.series, x])), issues = {};
    for (const q of d.quality) { const list = issues[q.slot] ||= new Set(); q.issues.forEach(x => list.add(x)); }
    for (const [k, v] of Object.entries(d.setup.slots)) if (!v.checked) (issues[k] ||= new Set()).add('unchecked');
    const chart = h('div', { class: 'hlTrend' }); let picked = null;
    const show = async key => {
      picked = key; const got = await A.call(`/health/${d.equipment_id}/series?key=${key}&days=${chartDays}`, { slow: true }); if (picked !== key || !chart.isConnected) return;
      const n = now.get(key);
      chart.replaceChildren(h('div', { class: 'row gap' }, h('h2', { class: 'grow' }, t('hlTrend')), [1, 7, 30].map(x => h('button', { type: 'button', class: chartDays === x ? 'primary' : '', 'aria-pressed': String(chartDays === x), onclick: () => { chartDays = x; show(key).catch(A.fail); } }, t('d' + x)))), curve(d.metrics.find(m => m.key === key), got, n?.p5 ?? null, n?.p95 ?? null), h('p', { class: 'muted' }, t('hlBand')));
    };
    const rows = d.metrics.filter(m => d.setup.slots[m.key] || now.has(m.key)).map(m => {
      const k = m.key, n = now.get(k), bool = m.kind === 'bool', list = [...issues[k] || []];
      return h('tr', {}, h('td', {}, bool ? nameOf(m) : h('button', { type: 'button', class: 'hlLink', onclick: () => show(k).catch(A.fail) }, nameOf(m))),
        h('td', { class: 'num', ...(m.derived ? {} : { 'data-live': k }) }, '—'), h('td', { class: 'num' }, bool ? '' : n?.value == null && list.includes('range') && !list.includes('nodata') ? h('span', { class: 'muted', style: 'white-space:normal' }, t('hlOut')) : vu(n?.value, m)), h('td', {}, bool ? '' : n?.median != null ? `${num(n.p5)} ~ ${vu(n.p95, m)}` : h('span', { class: 'muted' }, t('hlNoRange'))),
        h('td', { class: 'num' + (n?.dev != null && (n.value < n.p5 || n.value > n.p95) ? ' out' : '') }, n?.dev == null ? '' : (n.dev > 0 ? '+' : '') + num(n.dev)), h('td', {}, list.length ? list.map(x => pill(t('q_' + x), x === 'name' || x === 'unchecked' ? '' : 'warnP')) : h('span', { class: 'muted' }, t('hlOk'))));
    });
    const missing = d.metrics.filter(s => !s.derived && !d.setup.slots[s.key]).map(nameOf);
    return h('section', {}, h('h2', {}, t('hlValues')), h('div', { class: 'hlScroll' }, h('table', {}, h('thead', {}, h('tr', {}, ['hlItem', 'hlNow', 'hlHour', 'hlRange', 'hlDev', 'hlData'].map(x => h('th', {}, t(x))))), h('tbody', {}, rows))),
      missing.length > 0 && h('p', { class: 'muted' }, t('hlUnset', { x: missing.join(zh() ? '、' : ', ') })), chart);
  }

  function baselines(d, reload) {
    const pinned = d.setup.baseline_until;
    const pin = async until => { const s = d.setup; await A.call('/health/' + d.equipment_id, { method: 'PUT', body: { rev: s.rev, enabled: s.enabled, paused: s.paused, slots: s.slots, params: s.params, baseline_until: until } }); A.toast(t('saved')); reload(); };
    const look = b => A.dialog(`${t('hlBases')} · ${new Date(b.until * 1000).toLocaleDateString(A.locale())}`, h('div', { class: 'hlScroll' }, h('table', {}, h('thead', {}, h('tr', {}, ['hlItem', 'hlSamples', 'hlMean', 'hlMedian', 'hlRange', 'hlStd'].map(x => h('th', {}, t(x))))), h('tbody', {}, Object.entries(b.series).map(([k, v]) => [d.metrics.find(m => m.key === k), v]).filter(([m]) => m).map(([m, v]) => h('tr', {}, h('td', {}, nameOf(m)), h('td', { class: 'num' }, v.n), h('td', { class: 'num' }, num(v.mean)), h('td', { class: 'num' }, num(v.median)), h('td', {}, `${num(v.p5)} ~ ${vu(v.p95, m)}`), h('td', { class: 'num' }, num(v.std))))))), [[t('ok'), 'primary', null]]).classList.add('wide');
    return h('details', { class: 'card', open: pinned != null }, h('summary', {}, t('hlBases') + paren(d.baselines.length)), h('p', { class: 'muted' }, t('hlBaseNote')),
      d.baselines.map(b => h('div', { class: 'row hlBase' }, h('span', { class: 'grow' }, `${t('hlUntil')} ${new Date(b.until * 1000).toLocaleDateString(A.locale())} · ${t('hlSamples')} ${b.hours}`), pinned === b.until && pill(t('hlPinned'), 'good'), h('button', { type: 'button', onclick: () => look(b) }, t('hlShow')), d.can_edit && h('button', { type: 'button', onclick: () => pin(pinned === b.until ? null : b.until).catch(A.fail) }, t(pinned === b.until ? 'hlUnpin' : 'hlPin')))));
  }

  /* ---- 异常记录页 ---- */
  async function records(box, here) {
    const table = h('div'); let rows = [], total = 0, turn = 0;
    const load = async more => { const mine = ++turn; if (!more) { total = 0; if (rows.length) draw(); } /* 换了筛选：先收起「再显示」，免得接到旧结果后面 */
      let r; try { r = await A.call(`/health/cases?limit=50&offset=${more ? rows.length : 0}${sel.value === '*' ? '' : '&verdict=' + sel.value}`); } catch (e) { if (mine !== turn || !here()) return; if (!more) rows = []; draw(); throw e; }
      if (mine !== turn || !here()) return; rows = more ? [...rows, ...r.items.filter(x => !rows.some(y => y.id === x.id))] : r.items; total = r.total; draw(); };
    const sel = h('select', { 'aria-label': t('hlResult'), onchange: () => load().catch(A.fail) }, h('option', { value: '*' }, t('hlAllVerdicts')), ['', 'real', 'false', 'normal', 'unsure', 'sensor'].map(v => h('option', { value: v }, t('v_' + v))));
    const draw = () => { table.replaceChildren(rows.length ? h('div', { class: 'hlScroll' }, h('table', {}, h('thead', {}, h('tr', {}, ['hlWhen', 'hlPick', 'hlWhat', 'hlResult', 'hlCause'].map(x => h('th', {}, t(x))), h('th'))), h('tbody', {}, rows.map(c => h('tr', {}, h('td', {}, `${when(c.start)} – ${when(c.last_seen)}`), h('td', {}, `${c.code} ${say(c.names)}`), h('td', {}, title(c)), h('td', {}, vpill(c)), h('td', {}, c.cause), h('td', {}, h('button', { type: 'button', onclick: () => openCase(c.id, () => A.go('health')).catch(A.fail) }, t('hlShow'))))))), rows.length < total && h('div', { class: 'row gap' }, h('button', { type: 'button', onclick: e => { e.currentTarget.disabled = true; load(true).catch(A.fail); } }, t('hlMore', { x: total - rows.length })))) : h('div', { class: 'empty' }, t('hlNoRecords'))); };
    box.replaceChildren(h('div', { class: 'row gap' }, sel), table); await load();
  }

  A.pages.health = async (v, _, here) => {
    const got = await A.call('/health'); if (!here()) return; M = got; v.className = 'hlPage';
    const box = h('div'); let turn = 0; shown = null;
    const KEYS = ['device', 'process', 'records', 'templates'], NAMES = { device: 'hlDevice', process: 'hlProcess', records: 'hlRecords', templates: 'hlTemplates' };
    const btns = KEYS.map(k => h('button', { role: 'tab', type: 'button', onclick: () => show(k) }, t(NAMES[k])));
    async function show(k) {
      tab = k; const mine = ++turn; A.onLive = null; btns.forEach((b, i) => { const on = KEYS[i] === k; b.setAttribute('aria-selected', String(on)); b.classList.toggle('on', on); }); box.replaceChildren(h('div', { class: 'empty' }, t('loading')));
      const inner = h('div'), ok = () => here() && mine === turn;
      try { if (k === 'records') { await records(inner, ok); if (ok()) box.replaceChildren(inner); } else { box.replaceChildren(inner); await ({ device, process: A.processPage, templates: A.lib.page }[k])(inner, ok); } } catch (e) { if (ok()) box.replaceChildren(h('div', { class: 'empty' }, t('failed', { x: e.message }), h('div', { class: 'row' }, h('button', { onclick: () => show(k) }, t('retry'))))); }
    }
    v.replaceChildren(h('div', { class: 'row gap', role: 'tablist' }, btns), box); await show(tab);
  };
})();
