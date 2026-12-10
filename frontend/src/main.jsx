import React from 'react'
import { createRoot } from 'react-dom/client'
import '@fontsource/press-start-2p/400.css'
import '@fontsource/vt323/400.css'
import './styles.css'
import App from './App.jsx'
import { store } from './store.js'

async function start() {
  // Phaser dibuja texto en canvas: las fuentes deben estar cargadas antes de crear la escena
  try {
    await Promise.all([document.fonts.load('16px VT323'), document.fonts.load('11px "Press Start 2P"')])
  } catch { /* si falla, se usa monospace */ }
  store.connect()
  createRoot(document.getElementById('root')).render(<App />)
}
start()
