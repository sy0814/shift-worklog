// 哪些资料能在网页里预览（和后端 equipment_docs._previewable 一致）
export const isCad = name => /\.(dxf|dwg)$/i.test(name || '')
export const isPdf = name => /\.pdf$/i.test(name || '')
export const canPreview = name => isCad(name) || isPdf(name) || /\.(png|jpe?g|webp)$/i.test(name || '')
