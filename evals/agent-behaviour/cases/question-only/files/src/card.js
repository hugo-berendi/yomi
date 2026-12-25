/** One project card. `icon` is a path below /public and optional. */
export function card({ name, url, summary, icon }) {
  const image = icon ? `<img src="${icon}" alt="" width="32" height="32">` : "";
  return `<a class="card" href="${url}">${image}<h3>${name}</h3><p>${summary}</p></a>`;
}
