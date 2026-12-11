import React from 'react'
import { createRoot } from 'react-dom/client'
import '@fontsource/press-start-2p/400.css'
import '@fontsource/vt323/400.css'
import './styles.css'
import App from './App.jsx'
import { store } from './store.js'

// En el servidor, si la sesión vence, cualquier llamada a la API devuelve 401: vuelve a la página de acceso.
const nativeFetch = window.fetch.bind(window)
window.fetch = async (...args) => {
  const res = await nativeFetch(...args)
  const url = String(args[0]?.url || args[0] || '')
  if (res.status === 401 && url.includes('/api/') && !url.includes('/api/acceso/')) location.href = '/acceso'
  return res
}

async function start() {
  // Phaser dibuja texto en canvas: las fuentes deben estar cargadas antes de crear la escena
  try {
    await Promise.all([document.fonts.load('16px VT323'), document.fonts.load('11px "Press Start 2P"')])
  } catch { /* si falla, se usa monospace */ }
  store.connect()
  createRoot(document.getElementById('root')).render(<App />)
}
start()
