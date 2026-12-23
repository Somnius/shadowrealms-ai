/**
 * The picture address when it is an uploaded picture or comes from this site, else null. A stored
 * address on another server would show that server the IP of everyone who sees the picture.
 */
export function ownImage(src) {
  if (!src || typeof src !== 'string') return null;
  try {
    const url = new URL(src, window.location.origin);
    if (url.protocol === 'data:' || url.protocol === 'blob:') return src;
    return url.origin === window.location.origin ? src : null;
  } catch {
    return null;
  }
}
