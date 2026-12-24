/** The caller's voice list as the board sends it (/caller/settings `voices`). Pure. A synthetic
 *  voice is named "… (AI)" by the board and carries its pack's own line about how it was made
 *  (EU AI Act labelling, Soundpack v2); the picker shows that line for the chosen voice.*/
export type VoiceEntry = { key: string; label: string; ai_label?: string | null }

export function aiLineFor(list: ReadonlyArray<VoiceEntry>, key: string | null | undefined): string {
  const v = list.find(e => e.key === key)
  return v && typeof v.ai_label === 'string' ? v.ai_label : ''
}
