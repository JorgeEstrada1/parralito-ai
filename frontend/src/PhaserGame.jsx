import { useEffect, useRef } from 'react'
import Phaser from 'phaser'
import { OfficeScene } from './game/OfficeScene.js'
import { bus, store } from './store.js'

export default function PhaserGame() {
  const host = useRef(null)
  useEffect(() => {
    const game = new Phaser.Game({
      type: Phaser.AUTO,
      parent: host.current,
      width: 960,
      height: 560,
      backgroundColor: '#1d1430',
      pixelArt: true,
      scale: { mode: Phaser.Scale.FIT, autoCenter: Phaser.Scale.CENTER_BOTH },
      scene: [OfficeScene],
    })
    window.__parralitoOffice = game // útil para depurar desde la consola
    // Cuando la escena está lista, recibe el estado real actual
    const off = bus.on('scene-ready', () => {
      const s = store.getSnapshot()
      bus.emit('settings', s.settings)
      bus.emit('states', s.agentStates)
      if (s.radar) bus.emit('radar-status', s.radar)
    })
    return () => { off(); game.destroy(true) }
  }, [])
  return <div className="game" ref={host} />
}
