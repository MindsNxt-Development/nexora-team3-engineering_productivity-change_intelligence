export function touchSession(session: { lastSeen: number }, now: number): boolean {
  session.lastSeen = now;
  return true;
}
