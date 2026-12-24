/**
 * "My settings" on the Player ID screen: a player's
 * own checkout style, correction style, colour, Stats and Global. They are stored on the player's
 * roster row and follow whoever threw the dart; the tablet's own correction style is the fallback.
 * Pure: what the card shows, from the row the board sent (`/identity/status` → settings).
*/
import { statsGlobalState } from './roster_ui.ts'
import { validCorrection } from './correction.ts'

export const MY_SETTINGS_NOTE = 'These follow you: they apply whenever you throw on this board.'
export const SETTINGS_CORRECTION_NOTE = 'Correction style is set per player on Player ID.'

export type MySettingsRow = {
  checkout?: string | null
  correction?: unknown
  color?: string | null
  no_stats?: boolean
  no_global?: boolean
}

export type MySettingsView = {
  checkout: 'd20' | 'd16' | 'aggressive'
  /** '' = this tablet's style (the player set none)*/
  style: '' | 'tap' | 'crosshair'
  confirm: 'timeout' | 'button'
  confirmDisabled: boolean
  statsOn: boolean
  statsLabel: string
  globalOn: boolean
  globalLabel: string
  globalMuted: boolean
  globalTitle: string
  globalAsks: boolean
}

export function mySettingsView(row: MySettingsRow | null | undefined,
                               id: { has_id?: boolean; on_pass?: boolean;
                                     sharing?: string | null; global?: string | null }): MySettingsView {
  const r = row || {}
  const c = validCorrection(r.correction)
  const ck = r.checkout === 'd16' || r.checkout === 'aggressive' ? r.checkout : 'd20'
  const sg = statsGlobalState({ no_stats: !!r.no_stats, no_global: !!r.no_global,
                                has_id: id.has_id !== false, on_pass: !!id.on_pass, sharing: id.sharing,
                                global: id.global })
  return {
    checkout: ck,
    style: c ? (c.style as 'tap' | 'crosshair') : '',
    confirm: c ? (c.confirm as 'timeout' | 'button') : 'timeout',
    confirmDisabled: !!c && c.style === 'tap',
    statsOn: sg.statsOn, statsLabel: sg.statsLabel,
    globalOn: sg.globalOn, globalLabel: sg.globalLabel, globalMuted: sg.globalMuted, globalTitle: sg.globalTitle,
    globalAsks: sg.globalAsks,
  }
}
