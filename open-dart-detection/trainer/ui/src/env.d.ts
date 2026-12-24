declare module 'virtual:relay-provider' {
  export const relayProvider: import('./app/relay_boot').RelayProvider | null
}

declare module 'virtual:archive-step' {
  export function mountArchive(hooks: import('./lib/archive_view').ArchiveHooks): void
  export function clearArchive(): void
  export function openArchive(open: import('./lib/archive_view').ArchiveOpen): void
}
