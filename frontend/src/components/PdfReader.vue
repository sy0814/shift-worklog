<script setup>
import { onMounted, onBeforeUnmount, ref } from 'vue'
import { useI18n } from 'vue-i18n'

const props = defineProps({ src: { type: String, required: true } })
const emit = defineEmits(['failed'])
const { t } = useI18n()
const area = ref(null)
const current = ref(1)
const total = ref(0)
const zoom = ref(1)
const busy = ref(true)
let loading, pdf, render, observer, timer
let generation = 0
let closed = false

// Only retain one page. Bound canvas memory even for large engineering drawings.
async function draw() {
  if (!pdf || !area.value?.clientWidth || closed) return
  const id = ++generation
  render?.cancel()
  busy.value = true
  try {
    const page = await pdf.getPage(current.value)
    if (id !== generation) return
    const base = page.getViewport({ scale: 1 })
    const width = area.value.clientWidth * zoom.value
    const height = width * base.height / base.width
    const ratio = Math.min(window.devicePixelRatio || 1, 4096 / Math.max(width, height),
      Math.sqrt(8000000 / (width * height)))
    const viewport = page.getViewport({ scale: width * ratio / base.width })
    const canvas = document.createElement('canvas')
    canvas.width = Math.ceil(viewport.width)
    canvas.height = Math.ceil(viewport.height)
    canvas.style.width = width + 'px'
    canvas.style.height = height + 'px'
    render = page.render({ canvas, viewport })
    await render.promise
    if (id !== generation) return
    area.value.replaceChildren(canvas)
    page.cleanup()
    busy.value = false
  } catch (error) {
    if (id === generation && error.name !== 'RenderingCancelledException') emit('failed')
  }
}

function go(number) {
  current.value = Math.max(1, Math.min(total.value, Math.trunc(number) || 1))
  area.value.scrollTo(0, 0)
  draw()
}
function resize(factor) {
  zoom.value = Math.min(5, Math.max(1, factor))
  draw()
}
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
  render?.cancel()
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
      <button :aria-label="t('pdf.out')" :disabled="zoom <= 1" @click="resize(zoom / 1.5)">−</button>
      <button :aria-label="t('pdf.fit')" @click="resize(1)">{{ Math.round(zoom * 100) }}%</button>
      <button :aria-label="t('pdf.in')" :disabled="zoom >= 5" @click="resize(zoom * 1.5)">+</button>
    </div>
    <div v-loading="busy" class="sheet" ref="area"></div>
  </div>
</template>

<style scoped>
.reader { width:100%; height:100%; display:flex; flex-direction:column; }
.sheet { flex:1; overflow:auto; min-height:0; overscroll-behavior:contain; }
.sheet :deep(canvas) { display:block; max-width:none; }
.controls { display:flex; align-items:center; justify-content:center; flex-wrap:wrap; gap:4px; padding:4px 0; }
.controls button, .controls input { border:1px solid var(--el-border-color); border-radius:6px; background:var(--el-bg-color); color:inherit; min-width:36px; height:40px; font-size:16px; }
.controls input { width:48px; text-align:center; }
.controls button:disabled { opacity:.4; }
</style>
