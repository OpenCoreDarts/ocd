/** What an import says when a newer trainer's backup held parts this board left in the file.
 *  Counts only: never a file name, a path, or a version number.*/

export interface LeftOut {
  members?: number
  keys?: boolean
  household?: number
}

export function importLeftOutLine(left: LeftOut | null | undefined): string {
  if (!left) return ''
  const members = Math.max(0, Math.floor(Number(left.members) || 0))
  const household = Math.max(0, Math.floor(Number(left.household) || 0))
  let line = ''
  if (members > 0) {
    const one = members === 1
    line += ' This backup was made by a newer version: ' + members
      + (one
        ? ' part of it is not known to this board and stays in the file.'
        : ' parts of it are not known to this board and stay in the file.')
    if (left.keys) line += ' Keys are among them.'
    line += ' Update the trainer, then import it again.'
  }
  if (household > 0) {
    const one = household === 1
    line += ' ' + household + (one
      ? ' household pass in it needs a newer version: that player scans once more here,'
        + ' or the import after the update may bring it back.'
      : ' household passes in it need a newer version: those players scan once more here,'
        + ' or the import after the update may bring them back.')
  }
  return line
}
