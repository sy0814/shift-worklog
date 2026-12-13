import { onMounted, onUnmounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import dayjs from 'dayjs'
import api from './api'

const labels = {
  bindDept: ['请确认此预订所属的车间', 'Potvrdite pogon za ovaj nalog', 'Confirm the workshop for this booking'],
  day: ['单日', 'Dan', 'Day'],
  yesterday: ['昨天', 'Juče', 'Yesterday'],
  tomorrow: ['明天', 'Sutra', 'Tomorrow'],
  week: ['本周', 'Ove nedelje', 'This week'],
  five: ['五天', '5 dana', '5 days'],
  month: ['月表', 'Mesec', 'Month'],
  today: ['当前班次日', 'Tekući smenski dan', 'Current shift date'],
  main: ['主班组', 'Glavne grupe', 'Main teams'],
  all: ['全部班组', 'Sve grupe', 'All teams'],
  mine: ['我的班', 'Moja grupa', 'My team'],
  filters: ['筛选', 'Filteri', 'Filters'],
  clear: ['清除筛选', 'Obriši filtere', 'Clear filters'],
  more: ['更多设置', 'Više opcija', 'More options'],
  again: ['保存并继续', 'Sačuvaj i nastavi', 'Save & add another'],
  draft: ['放弃未保存的修改？', 'Odbaciti nesačuvane izmene?', 'Discard unsaved changes?'],
  nextMissing: ['未找到下次巡查，请检查规则', 'Proverite pravilo, nema sledeće kontrole', 'No next inspection. Check rule.'],
  recent: ['最近选择', 'Nedavno izabrani', 'Recent selections'],
  copy: ['沿用上次内容', 'Preuzmi prethodni tekst', 'Reuse last text'],
  scope: ['按人员跨班组查询', 'Radnik u svim grupama', 'Person across teams'],
}

export function useShiftLabels() {
  const { locale } = useI18n()
  return key => labels[key][{ zh: 0, sr: 1, en: 2 }[locale.value] ?? 0]
}

export function useCompactLayout() {
  const query = window.matchMedia('(max-width: 767px)')
  const compact = ref(query.matches)
  const sync = () => { compact.value = query.matches }
  onMounted(() => query.addEventListener('change', sync))
  onUnmounted(() => query.removeEventListener('change', sync))
  return compact
}

// Keep the factory shift date separate from the device calendar date.
export function useShiftDate() {
  const today = ref(dayjs().format('YYYY-MM-DD'))
  let timer
  async function refresh() {
    try {
      const { data, headers } = await api.get('/shifts/now', { silent: true })
      if (!headers['x-from-cache']) today.value = data.current.shift_date
    } catch { /* Keep the last known date offline. */ }
  }
  onMounted(() => {
    refresh()
    timer = setInterval(refresh, 60000)
  })
  onUnmounted(() => clearInterval(timer))
  return today
}
