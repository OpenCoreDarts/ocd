/**
 * The side column says "Board camera" only while that webcam is publishing.
 * A lean /poll omits the field — leave the line as it is. Anything but `on` hides it.
*/
export function boardCameraLine(
  v: { board_camera?: string | null } | null | undefined,
): string | null {
  if (!v || v.board_camera == null) return null
  return v.board_camera === 'on' ? 'Board camera' : ''
}
