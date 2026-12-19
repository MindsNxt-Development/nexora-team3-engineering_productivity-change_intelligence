export function touchSession(session: { lastSeen: number }, now: number): boolean {
  const inactiveMs = now - session.lastSeen;
  if (inactiveMs > 15 * 60 * 1000) {
    return false;
  }
  session.lastSeen = now;
  return true;
}
