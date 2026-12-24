/** LAN build: there is no relay provider. The hub build aliases this module to the
 *  hosted dart-room provider, which lives outside this open tree — see vite.config.ts.*/
import type { RelayProvider } from './relay_boot.ts'

export const relayProvider: RelayProvider | null = null
