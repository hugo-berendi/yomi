import { createRoot } from 'react-dom/client'
import { BotRow } from './plugins/hermes-bots/bot-row'
import { botChatHeaderIdentity } from './plugins/hermes-bots/chat-header-identity'
import { $botMeta, $lastRoster } from './plugins/hermes-bots/data'
import { $groupChats } from './plugins/hermes-bots/group-chat'
import { $petInfo } from './store/pet'

// Two frames per row. Red identifies the activity, green the frame.
const sheet = document.createElement('canvas')
sheet.width = 32
sheet.height = 48
const ctx = sheet.getContext('2d')!
for (let row = 0; row < 3; row++) {
  for (let frame = 0; frame < 2; frame++) {
    ctx.fillStyle = `rgb(${50 + 80 * row}, ${frame * 200}, 0)`
    ctx.fillRect(frame * 16, row * 16, 16, 16)
  }
}
const photo = sheet.toDataURL()
const info = {
  enabled: true, slug: 'ciel', mime: 'image/png', spritesheetBase64: photo.split(',')[1],
  frameW: 16, frameH: 16, framesPerState: 2, loopMs: 300, scale: 0.33,
  stateRows: ['idle', 'review', 'running'], framesByState: { idle: 2, review: 2, run: 2 }
}
const root = createRoot(document.getElementById('root')!)
function show(name = 'default', working = false, connectionId = undefined) {
  const bot = { name, connectionId, canonical_session: { id: 'chat' },
    worker_session: working ? { last_active: Date.now() / 1000 } : undefined }
  $lastRoster.set([bot])
  $botMeta.set({ [name]: { image: photo } })
  const identity = botChatHeaderIdentity({ sessionId: 'chat', title: 'Bot Chat' })!
  root.render(<><header>{identity.badge}</header><aside><BotRow bot={bot} /></aside></>)
}
Object.assign(window, {
  show,
  pet: (changes = {}) => $petInfo.set({ ...info, ...changes }),
  think: active => $groupChats.set(active ? { room: { running: true, turn: { name: 'default' } } } : {})
})
show()
