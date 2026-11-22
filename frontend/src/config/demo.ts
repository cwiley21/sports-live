/** Build-time public demo flag. Only the literal string 'true' enables it; UI hiding only. */
export const PUBLIC_DEMO: boolean = import.meta.env.VITE_PUBLIC_DEMO === 'true';

const rawVideoUrl = import.meta.env.VITE_DEMO_VIDEO_URL ?? '';

/** Optional demo video link; only https:// URLs are accepted. */
export const DEMO_VIDEO_URL: string = rawVideoUrl.startsWith('https://') ? rawVideoUrl : '';
