import { host, useValue } from '@hermes/plugin-sdk'
import { useStore } from '@nanostores/react'
import { useEffect, useState, useSyncExternalStore, type ReactNode } from 'react'

import { PetSprite } from '@/components/pet/pet-sprite'
import { $petInfo, $petProfile } from '@/store/pet'

import { $focusedBotOwner, focusedRosterOwner } from './bot-state'
import { $activeGroupMemberKeys } from './group-presence'
import { botWorkingMood, useTurnBusy } from './row-helpers'
import type { RosterRow } from './types'

const motion = window.matchMedia('(prefers-reduced-motion: reduce)')
function subscribe(notify: () => void) {
  motion.addEventListener('change', notify)
  return () => motion.removeEventListener('change', notify)
}

type Props = { bot: RosterRow; size: number; children: ReactNode }

export function CielFace(props: Props) {
  const { bot, children } = props
  const target = bot.route?.targetProfile || bot.targetProfile || bot.name
  if (bot.name !== 'default' || target !== 'default' || bot.remoteSource) {
    return children
  }
  return <PetFace {...props} />
}

function PetFace({ bot, size, children }: Props) {
  const info = useStore($petInfo)
  const profile = useStore($petProfile)
  const owner = focusedRosterOwner(useValue($focusedBotOwner))
  const busy = useTurnBusy()
  const groups = useValue($activeGroupMemberKeys)
  const connection = String(useValue(host.state.connectionId) || 'local').trim()
  const source = bot.route?.connectionId || bot.connectionId
  const reduced = useSyncExternalStore(subscribe, () => motion.matches)
  const [loaded, setLoaded] = useState<string>()
  const eligible = info.enabled && info.slug === 'ciel' && profile === 'default' && (!source || source === connection)
  const sheet = eligible ? info.spritesheetBase64 : undefined

  // Keep the original avatar until this particular sheet has decoded.
  useEffect(() => {
    if (!sheet) {
      setLoaded(undefined)
      return
    }
    const image = new Image()
    image.onload = () => {
      if (image.naturalWidth >= (info.frameW ?? 192) && image.naturalHeight >= (info.frameH ?? 208)) {
        setLoaded(sheet)
      }
    }
    image.src = `data:${info.mime ?? 'image/webp'};base64,${sheet}`
    return () => { image.onload = null }
  }, [sheet, info.mime, info.frameW, info.frameH])

  if (!sheet || loaded !== sheet) return children

  const mood = botWorkingMood(bot, owner, busy, connection, Date.now(), groups)
  const state = mood === 'think' ? 'review' : mood === 'work' ? 'run' : 'idle'
  const scale = size / Math.max(info.frameW ?? 192, info.frameH ?? 208)
  return (
    <span aria-hidden="true" data-bot-face={bot.name}
      style={{ display: 'inline-grid', placeItems: 'center', width: size, height: size }}>
      <PetSprite
        info={{ ...info, scale, framesByState: reduced ? { idle: 1 } : info.framesByState }}
        stateOverride={reduced ? 'idle' : state}
      />
    </span>
  )
}
