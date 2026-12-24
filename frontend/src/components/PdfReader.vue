<script setup>
import { onMounted, onBeforeUnmount, ref } from 'vue'
import { useI18n } from 'vue-i18n'

const props = defineProps({ src: { type: String, required: true } })
const emit = defineEmits(['failed'])
const { t } = useI18n()
const MAX_ZOOM = 20 // 相对「适应宽度」
const area = ref(null)
const current = ref(1)
const total = ref(0)
const zoom = ref(1)
const busy = ref(true)
let loading, pdf, page, observer, timer
let base, detail, task // base = 整页底图；detail = 停下来以后按屏幕清晰度重画的可见部分
let width = 0, height = 0 // zoom = 1 时整页的大小（CSS 像素）
let stageW = 0, stageH = 0
let x = 0, y = 0 // 页面左上角在显示区里的位置
let generation = 0
let closed = false

const minZoom = () => Math.min(1, stageH / height || 1)

async function paint(canvas, cssW, cssH, scale, offsetX, offsetY) {
  const ratio = Math.min(window.devicePixelRatio || 1, 4096 / Math.max(cssW, cssH), Math.sqrt(8000000 / (cssW * cssH)))
  canvas.width = Math.ceil(cssW * ratio)
  canvas.height = Math.ceil(cssH * ratio)
  canvas.style.width = cssW + 'px'
  canvas.style.height = cssH + 'px'
  task = page.render({ canvas, viewport: page.getViewport({ scale: scale * ratio, offsetX: offsetX * ratio, offsetY: offsetY * ratio }) })
  await task.promise
}

// 换页或显示区大小变了：重新画整页底图
async function draw() {
  if (!pdf || !area.value?.clientWidth || closed) return
  const id = ++generation
  clearTimeout(timer)
  task?.cancel()
  busy.value = true
  try {
    const next = await pdf.getPage(current.value)
    if (id !== generation) return
    if (page && page !== next) page.cleanup()
    page = next
    const size = page.getViewport({ scale: 1 })
    const old = width
    stageW = area.value.clientWidth
    stageH = area.value.clientHeight
    width = stageW
    height = width * size.height / size.width
    if (old) { x *= width / old; y *= width / old }
    const canvas = document.createElement('canvas')
    await paint(canvas, width, height, width / size.width, 0, 0)
    if (id !== generation) return
    base = canvas
    detail = null
    area.value.replaceChildren(base)
    busy.value = false
    place()
  } catch (error) {
    if (id === generation && error.name !== 'RenderingCancelledException') emit('failed')
  }
}

// 放大后底图会糊：只把看得见的那一块按屏幕清晰度重画，放多大都清楚，内存也不涨
async function sharpen() {
  if (!base || closed || zoom.value <= 1) return
  const id = ++generation
  task?.cancel()
  const at = { x, y, zoom: zoom.value }
  const canvas = document.createElement('canvas')
  try {
    await paint(canvas, stageW, stageH, width * at.zoom / page.getViewport({ scale: 1 }).width, at.x, at.y)
    if (id !== generation) return
    detail?.canvas.remove()
    detail = { canvas, ...at }
    area.value.append(canvas)
    place(false)
  } catch (error) {
    if (id === generation && error.name !== 'RenderingCancelledException') console.warn('PDF detail', error)
  }
}

function place(later = true) {
  const limit = (at, size, stage) => size <= stage ? (stage - size) / 2 : Math.min(0, Math.max(stage - size, at))
  x = limit(x, width * zoom.value, stageW)
  y = limit(y, height * zoom.value, stageH)
  if (base) base.style.transform = `translate(${x}px, ${y}px) scale(${zoom.value})`
  if (detail) {
    const k = zoom.value / detail.zoom
    detail.canvas.style.transform = `translate(${x - detail.x * k}px, ${y - detail.y * k}px) scale(${k})`
  }
  if (!later || busy.value) return
  clearTimeout(timer)
  timer = setTimeout(sharpen, 180)
}

// 以 (px, py) 为中心缩放，那一点保持不动
function zoomAt(value, px = stageW / 2, py = stageH / 2) {
  const next = Math.min(MAX_ZOOM, Math.max(minZoom(), value))
  const k = next / zoom.value
  x = px - (px - x) * k
  y = py - (py - y) * k
  zoom.value = next
  place()
}
function fit() {
  zoom.value = 1
  x = y = 0
  place()
}
function go(number) {
  current.value = Math.max(1, Math.min(total.value, Math.trunc(number) || 1))
  x = y = 0
  draw()
}

function onWheel(event) {
  const box = area.value.getBoundingClientRect()
  const step = event.deltaY * (event.deltaMode === 1 ? 33 : 1) // Firefox 按行给
  // 触控板双指捏合 = 带 ctrlKey 的小步滚轮
  zoomAt(zoom.value * Math.exp(-Math.max(-150, Math.min(150, step)) * (event.ctrlKey ? 0.01 : 0.0015)),
    event.clientX - box.left, event.clientY - box.top)
}
const fingers = new Map()
function onDown(event) {
  if (event.pointerType === 'mouse' && event.button > 1) return
  event.preventDefault()
  area.value.setPointerCapture(event.pointerId)
  fingers.set(event.pointerId, { x: event.clientX, y: event.clientY })
}
function grip() {
  const [a, b = a] = [...fingers.values()]
  return { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2, gap: Math.hypot(a.x - b.x, a.y - b.y) }
}
function onMove(event) {
  if (!fingers.has(event.pointerId) || busy.value) return
  const before = grip()
  fingers.set(event.pointerId, { x: event.clientX, y: event.clientY })
  const after = grip()
  const box = area.value.getBoundingClientRect()
  x += after.x - before.x
  y += after.y - before.y
  if (before.gap && after.gap) zoomAt(zoom.value * after.gap / before.gap, after.x - box.left, after.y - box.top)
  else place()
}
const onUp = event => fingers.delete(event.pointerId)

onMounted(async () => {
  try {
    const lib = await import('pdfjs-dist/legacy/build/pdf.mjs')
    if (closed) return
    const root = import.meta.env.DEV ? '/node_modules/pdfjs-dist/' : '/pdfjs/'
    lib.GlobalWorkerOptions.workerSrc = root + (import.meta.env.DEV ? 'legacy/build/pdf.worker.min.mjs' : 'worker.js')
    const url = new URL(props.src, location.href)
    const start = Number(new URLSearchParams(url.hash.slice(1)).get('page'))
    url.hash = ''
    loading = lib.getDocument({
      url: url.href, cMapUrl: root + 'cmaps/', cMapPacked: true,
      standardFontDataUrl: root + 'standard_fonts/', wasmUrl: root + 'wasm/',
      isEvalSupported: false, disableStream: true, disableAutoFetch: true, rangeChunkSize: 262144,
    })
    loading.onPassword = () => emit('failed')
    pdf = await loading.promise
    if (closed) return
    total.value = pdf.numPages
    current.value = Math.max(1, Math.min(total.value, Math.trunc(start) || 1))
    observer = new ResizeObserver(() => {
      clearTimeout(timer)
      timer = setTimeout(draw, 100)
    })
    observer.observe(area.value)
  } catch {
    if (!closed) emit('failed')
  }
})
onBeforeUnmount(() => {
  closed = true
  generation++
  clearTimeout(timer)
  observer?.disconnect()
  task?.cancel()
  loading?.destroy()
})
</script>

<template>
  <div class="reader">
    <div v-if="total" class="controls">
      <button :aria-label="t('pdf.prev')" :disabled="current <= 1" @click="go(current - 1)">‹</button>
      <input :aria-label="t('pdf.page')" type="number" min="1" :max="total" :value="current"
        @change="go(+$event.target.value); $event.target.value = current" @keydown.enter="$event.target.blur()">
      <span>/ {{ total }}</span>
      <button :aria-label="t('pdf.next')" :disabled="current >= total" @click="go(current + 1)">›</button>
      <button :aria-label="t('pdf.out')" :disabled="busy" @click="zoomAt(zoom / 1.5)">−</button>
      <button :aria-label="t('pdf.fit')" class="percent" :disabled="busy" @click="fit">{{ Math.round(zoom * 100) }}%</button>
      <button :aria-label="t('pdf.in')" :disabled="busy || zoom >= MAX_ZOOM" @click="zoomAt(zoom * 1.5)">+</button>
    </div>
    <div v-loading="busy" class="sheet-box">
      <div ref="area" class="sheet" @wheel.prevent="onWheel" @pointerdown="onDown" @pointermove="onMove"
        @pointerup="onUp" @pointercancel="onUp" @lostpointercapture="onUp"></div>
    </div>
  </div>
</template>

<style scoped>
.reader { width:100%; height:100%; display:flex; flex-direction:column; }
.sheet-box { flex:1; min-height:0; position:relative; }
.sheet { position:absolute; inset:0; overflow:hidden; touch-action:none; cursor:grab; }
.sheet:active { cursor:grabbing; }
.sheet :deep(canvas) { position:absolute; left:0; top:0; max-width:none; transform-origin:0 0; }
.controls { display:flex; align-items:center; justify-content:center; flex-wrap:wrap; gap:4px; padding:4px 0; }
.controls button, .controls input { border:1px solid var(--el-border-color); border-radius:6px; background:var(--el-bg-color); color:inherit; min-width:36px; height:40px; font-size:16px; }
.controls .percent { min-width:68px; }
.controls input { width:48px; text-align:center; }
.controls button:disabled { opacity:.4; }
</style>
