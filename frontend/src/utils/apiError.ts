// Server errors arrive as { error } (custom handler) or { detail } (FastAPI); detail may be a validation array.
export function apiErrorMessage(err: any, fallback: string): string {
  const data = err?.response?.data;
  const msg = data?.error ?? data?.detail;
  if (typeof msg === 'string' && msg) return msg;
  // Structured refusals arrive as error: { code, message }.
  if (msg && typeof msg === 'object' && typeof msg.message === 'string' && msg.message) return msg.message;
  return fallback;
}
