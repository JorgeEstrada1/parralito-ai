// Subida con progreso real (bytes enviados) usando XMLHttpRequest
export function xhrUpload(url, formData, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', url)
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress?.({ pct: Math.round((e.loaded / e.total) * 100), label: 'Subiendo' })
    xhr.upload.onload = () => onProgress?.({ pct: 100, label: 'Validando archivo' })
    xhr.onload = () => {
      let data = {}
      try { data = JSON.parse(xhr.responseText) } catch { /* respuesta no JSON */ }
      if (xhr.status >= 400) reject(new Error(typeof data.detail === 'string' ? data.detail : 'No se pudo subir el archivo.'))
      else resolve(data)
    }
    xhr.onerror = () => reject(new Error('Error de red al subir.'))
    xhr.send(formData)
  })
}
