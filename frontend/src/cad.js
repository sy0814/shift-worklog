// CAD 图纸阅读（DXF / DWG）：全部在浏览器里解析和显示，服务器只发文件。
// 组件较大（几 MB），只在打开 CAD 图时由 CadReader.vue 动态加载，不进离线缓存。
// 图里的字体一律换成 public/cad/fonts 的两个：拉丁字母（含塞语）、数字、符号用 Liberation Sans，中文用 Droid Sans Fallback
// （fonts.json 里的 simsun / hztxt 是组件默认的备用字体名，不是真的宋体）。
// DWG 由 LibreDWG（GPL-3.0）在独立的 Web Worker 里解析。字体只用本机的 /cad/fonts，不连外网。
import { AcApDocManager, AcApOpenViewMode, AcApSettingManager, AcEdOpenMode, AcEdViewMode } from '@mlightcad/cad-simple-viewer'
import { AcDbDatabase, AcDbDatabaseConverterManager, AcDbFileType, AcGeBox2d, AcDbNativeDxfConverter, AcDbSysVarManager, acdbHostApplicationServices } from '@mlightcad/data-model'
import { AcDbLibreDwgConverter } from '@mlightcad/libredwg-converter'
import { DoubleSide } from 'three'
import { translateDrawing } from './cadTranslate'
import { collectTexts, matchTexts, placedTexts } from './cadSearch'

const root = new URL('/cad/', location.href).href
const dev = (path) => new URL('/node_modules/@mlightcad/' + path, location.href).href
const DWG_WORKER = import.meta.env.DEV ? dev('libredwg-converter/dist/libredwg-parser-worker.js') : root + 'libredwg-parser-worker.js'
const TEXT_WORKER = import.meta.env.DEV ? dev('cad-simple-viewer/dist/mtext-renderer-worker.js') : root + 'mtext-renderer-worker.js'

// 组件内部是单例：上一张图完全关掉以后才能开下一张，包括「还没打开完就被关掉」的（换语言时常见）
let last = Promise.resolve()

// 取不出文字不影响看图，也不能当成「没有文字」交上去
function safeTexts(db) {
  try {
    return collectTexts(db)
  } catch (error) {
    console.warn('CAD text', error)
    return null
  }
}

// 要看译文时：文件读完、还没画之前换掉文字（组件先攒着「加了图形」的通知，换完再一起发出来画）
function withTranslation(converter, ask, done) {
  const read = converter.read.bind(converter)
  converter.read = async (data, db, options) => {
    db.beginEventBatch()
    try {
      await read(data, db, options)
      const texts = safeTexts(db) // 要原文：换字以前取
      done(await translateDrawing(db, ask), texts)
    } finally {
      await db.endEventBatchChunked(200, () => new Promise(next => setTimeout(next)))
    }
  }
  return converter
}

function register(wrap = converter => converter) {
  AcDbDatabaseConverterManager.instance.register(AcDbFileType.DWG, wrap(new AcDbLibreDwgConverter({
    convertByEntityType: false, useWorker: true, parserWorkerUrl: DWG_WORKER, timeout: 180000,
  })))
  AcDbDatabaseConverterManager.instance.register(AcDbFileType.DXF, wrap(new AcDbNativeDxfConverter()))
}

// 只取文字、不显示（资料窗口在后台补读，见 cadIndex.js）
export async function readTexts(name, content, stillWanted) {
  const before = last
  let release
  last = new Promise(done => { release = done })
  await before
  try {
    if (!stillWanted()) return null
    register()
    const db = new AcDbDatabase()
    await db.read(content, { readOnly: true }, /\.dxf$/i.test(name) ? AcDbFileType.DXF : AcDbFileType.DWG)
    if ([...db.tables.blockTable.newIterator()].every(b => b.newIterator().next().done)) throw new Error('empty drawing')
    return collectTexts(db)
  } finally {
    release()
  }
}

// ask 不为空时把中文换成译文（见 cadTranslate.js），返回值的 translated 是换了几条
export async function openCad(container, name, content, stillWanted, ask) {
  const before = last
  let release
  last = new Promise(done => { release = done })
  await before
  if (!stillWanted()) { release(); return null }
  try {
    return await open(container, name, content, stillWanted, ask, release)
  } catch (error) {
    if (!error?.closing) release() // 组件都没启动起来：没有要关的
    throw error
  }
}

// 关掉（close）以后才调 release，让下一张图开始
async function open(container, name, content, stillWanted, ask, release) {
  let translated = null, texts = null, placed = null, mark = null
  register(converter => ask ? withTranslation(converter, ask, (info, items) => { translated = info; texts = items }) : converter)
  // 命令行、方向盘、坐标这些制图工具都不要，只看图
  AcApSettingManager.instance.apply({ isShowCommandLine: false, isShowViewCubeCompass: false, isShowCoordinate: false, isShowShortCutToolbar: false }, { persist: false })
  const unmark = () => { mark?.remove(); mark = null }
  const manager = AcApDocManager.createInstance({
    container, autoResize: true, baseUrl: root, simpleUi: false, notificationCenter: false,
    builtinOpenFileDialog: false, disableExport: true, entityHoverEnabled: false, openFileProgressShowBrand: false,
    webworkerFileUrls: { mtextRender: TEXT_WORKER, dwgParser: DWG_WORKER },
  })
  // 文字还在后台排的时候直接关会报错：最多等 5 秒
  const close = async () => {
    unmark()
    try {
      await Promise.race([manager.curView.waitUntilIdle(), new Promise(done => setTimeout(done, 5000))])
    } catch { /* 照样关 */ }
    try {
      await manager.destroy()
    } catch { /* 关不干净也不能挡住下一张 */ }
    release()
  }
  // 线条画完就能看了；文字很多的图，文字接着在后台一批批补上（textReady）
  const drawn = new Promise((resolve, reject) => {
    manager.events.initialSceneReady.addEventListener(resolve)
    manager.events.openFailed.addEventListener(e => reject(e.error || new Error('open failed: ' + e.phase)))
    manager.events.openCancelled.addEventListener(() => reject(new Error('open cancelled')))
  })
  drawn.catch(() => {})
  try {
    // 排字在几个后台线程里同时做。网页打开后第一次看图时，字体没读完就开始排的那些字会一直空着：等字体都读好再开图
    await manager.awaitPresetFontsReady()
    // 组件只画文字的正面，镜像的图块里字就看不见了：两面都画
    const styles = manager.curView.renderer.styleManager, fill = styles.getMTextFillMaterial.bind(styles)
    styles.getMTextFillMaterial = (...args) => {
      const material = fill(...args)
      material.side = DoubleSide
      return material
    }
    const ok = await manager.openDocument(name, content, {
      mode: AcEdOpenMode.Read, openViewMode: AcApOpenViewMode.Extents, textLoading: 'background',
    })
    if (!ok) throw new Error('unreadable drawing')
    // 坏文件有时也「成功」，只是一个图形都没有
    if (![...manager.curDocument.database.tables.blockTable.newIterator()].some(b => !b.newIterator().next().done)) throw new Error('empty drawing')
    // 连着两次都说线条排完了、而且有了范围，才算画好（刚读完时会短暂地说「没有要排的」）；最多等 60 秒
    for (let calm = 0, tries = 0; calm < 2 && tries < 600; tries++) {
      if (!stillWanted()) break
      await new Promise(done => setTimeout(done, 100))
      calm = !manager.curView.isConvertingEntities && manager.curView.getDrawingExtents() ? calm + 1 : 0
    }
    const view = manager.curView
    view.mode = AcEdViewMode.PAN
    const db = manager.curDocument.database
    AcDbSysVarManager.instance().setVar('UCSICON', 0, db)
    const fit = () => {
      const box = view.getDrawingExtents()
      if (box) view.zoomTo(box)
    }
    fit()
    const store = manager.curDocument.layerStore
    return {
      close,
      translated,
      texts: texts || safeTexts(db),
      textReady: drawn.catch(() => {}),
      fit,
      zoom: factor => view.flyTo(view.center, view.internalCamera.zoom * factor),
      layers: () => store.getLayers().map(l => ({ name: l.name, color: l.cssColor, on: l.isOn && !l.isFrozen })),
      setLayer(layer, on) {
        if (on) store.setLayerFrozen(layer, false)
        store.setLayerOn(layer, on)
      },
      layouts: () => [...db.objects.layout.newIterator()].sort((a, b) => a.tabOrder - b.tabOrder)
        .map(l => ({ id: l.blockTableRecordId, name: l.layoutName })),
      layout: () => view.activeLayoutBtrId,
      find: terms => matchTexts(placed ??= placedTexts(db), terms),
      // 放大到这一处，画个框；拖动、缩放时框跟着走
      async locate({ layout, box: [x0, y0, x1, y1] }) {
        unmark()
        const mine = mark = document.createElement('div')
        if (layout !== view.activeLayoutBtrId) {
          acdbHostApplicationServices().layoutManager.setCurrentLayoutBtrId(layout, db)
          await new Promise(done => setTimeout(done, 300))
          await Promise.race([view.waitUntilIdle(), new Promise(done => setTimeout(done, 3000))])
          if (mark !== mine) return
        }
        const w = x1 - x0, h = y1 - y0, side = Math.max(w, h) * 1.5 + Math.min(w, h) * 12 // 周围留一片，看得出在图上哪里
        const cx = (x0 + x1) / 2, cy = (y0 + y1) / 2
        view.zoomTo(new AcGeBox2d({ x: cx - side / 2, y: cy - side / 2 }, { x: cx + side / 2, y: cy + side / 2 }), 1)
        mine.className = 'cad-mark'
        container.append(mine)
        const follow = () => {
          if (mark !== mine) return
          const a = view.worldToScreen({ x: x0, y: y0 }), b = view.worldToScreen({ x: x1, y: y1 })
          const left = Math.min(a.x, b.x) - 4, top = Math.min(a.y, b.y) - 4
          Object.assign(mine.style, { transform: `translate(${left}px, ${top}px)`, width: Math.abs(a.x - b.x) + 8 + 'px', height: Math.abs(a.y - b.y) + 8 + 'px' })
          requestAnimationFrame(follow)
        }
        follow()
      },
      unmark,
      setLayout: id => acdbHostApplicationServices().layoutManager.setCurrentLayoutBtrId(id, db),
    }
  } catch (error) {
    close()
    throw Object.assign(new Error('open failed', { cause: error }), { closing: true })
  }
}
