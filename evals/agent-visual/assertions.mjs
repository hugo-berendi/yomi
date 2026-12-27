// Layout and accessibility assertions that run inside the page. The function
// is serialized into the browser, so it must not use anything from this module.
// Horizontal page overflow and unnamed controls are measured in run.mjs.
export function pageAssertions() {
  const INTERACTIVE = "a[href], button, input:not([type=hidden]), select, textarea, summary, [role=button], [role=tab], [role=link], [tabindex]:not([tabindex='-1'])";
  const describe = (element) =>
    `${element.tagName.toLowerCase()}${element.id ? `#${element.id}` : ""} "${(element.innerText || element.getAttribute("aria-label") || "").trim().slice(0, 40)}"`;
  const shown = (element) => {
    const rect = element.getBoundingClientRect();
    // 1px boxes are the usual "visually hidden" pattern for screen readers.
    return rect.width > 1 && rect.height > 1 && element.checkVisibility({ opacityProperty: true, visibilityProperty: true });
  };
  const textElements = [...document.body.querySelectorAll("*")].filter((element) =>
    !["SCRIPT", "STYLE", "OPTION"].includes(element.tagName) && shown(element) &&
    [...element.childNodes].some((node) => node.nodeType === Node.TEXT_NODE && node.textContent.trim()));

  // Text is clipped when a box that hides its overflow cuts it, at any depth,
  // also inside a scroll container. Content that a scroll container can scroll
  // to is reachable, except in a tab strip, where a cut tab reads as broken.
  const clippedText = textElements.filter((element) => {
    const rects = [...element.childNodes]
      .filter((node) => node.nodeType === Node.TEXT_NODE && node.textContent.trim())
      .flatMap((node) => {
        const range = document.createRange();
        range.selectNodeContents(node);
        return [...range.getClientRects()];
      });
    for (let box = element; box && box !== document.body; box = box.parentElement) {
      const style = getComputedStyle(box);
      const bounds = box.getBoundingClientRect();
      const tabs = box.getAttribute("role") === "tablist";
      const cuts = (overflow) => overflow === "hidden" || overflow === "clip" || (tabs && overflow !== "visible");
      if (cuts(style.overflowX) && rects.some((r) => r.left < bounds.left - 1 || r.right > bounds.right + 1)) return true;
      if (cuts(style.overflowY) && rects.some((r) => r.top < bounds.top - 3 || r.bottom > bounds.bottom + 3)) return true;
      // Further out, a scroll container brings the text into view.
      if (/auto|scroll/.test(style.overflowX + style.overflowY) && !tabs) break;
    }
    return false;
  }).map(describe);

  const controls = [...document.querySelectorAll(INTERACTIVE)].filter(shown);
  // A fixed or sticky bar covers whatever scrolls beneath it by design.
  const pinned = (element) => {
    for (let box = element; box; box = box.parentElement) {
      if (/fixed|sticky/.test(getComputedStyle(box).position)) return true;
    }
    return false;
  };
  const scrolls = document.documentElement.scrollHeight > document.documentElement.clientHeight;
  const overlappingControls = [];
  for (const [index, first] of controls.entries()) {
    for (const second of controls.slice(index + 1)) {
      if (first.contains(second) || second.contains(first)) continue;
      if (scrolls && pinned(first) !== pinned(second)) continue;
      const hit = [...first.getClientRects()].some((a) => [...second.getClientRects()].some((b) =>
        Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1 &&
        Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 1));
      if (hit) overlappingControls.push(`${describe(first)} and ${describe(second)}`);
    }
  }

  // A canvas turns every CSS colour syntax into RGBA.
  const context = document.createElement("canvas").getContext("2d", { willReadFrequently: true });
  const rgba = (colour) => {
    context.clearRect(0, 0, 1, 1);
    context.fillStyle = colour;
    context.fillRect(0, 0, 1, 1);
    const [r, g, b, a] = context.getImageData(0, 0, 1, 1).data;
    return [r, g, b, a / 255];
  };
  const over = (top, bottom) => [0, 1, 2].map((i) => top[i] * top[3] + bottom[i] * (1 - top[3])).concat(1);
  const luminance = (colour) => colour.slice(0, 3)
    .map((value) => value / 255)
    .map((value) => value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4)
    .reduce((sum, value, i) => sum + value * [0.2126, 0.7152, 0.0722][i], 0);
  const lowContrast = [];
  // Text over images or gradients cannot be judged from styles; it is counted.
  let unjudgedContrast = 0;
  for (const element of textElements) {
    if (element.closest(":disabled, [aria-disabled=true]")) continue;
    const layers = [];
    let image = false;
    let opacity = 1;
    for (let box = element; box; box = box.parentElement) {
      const style = getComputedStyle(box);
      opacity *= Number(style.opacity);
      if (layers.at(-1)?.[3] === 1) continue;
      image ||= style.backgroundImage !== "none";
      layers.push(rgba(style.backgroundColor));
    }
    if (image) {
      unjudgedContrast += 1;
      continue;
    }
    const background = layers.reverse().reduce((bottom, top) => over(top, bottom), [255, 255, 255, 1]);
    const style = getComputedStyle(element);
    // SVG text is painted with fill, not color.
    const ink = rgba(element instanceof SVGElement ? style.fill : style.color);
    ink[3] *= opacity;
    const [light, dark] = [luminance(over(ink, background)), luminance(background)].sort((a, b) => b - a);
    const ratio = (light + 0.05) / (dark + 0.05);
    const size = parseFloat(style.fontSize);
    const needed = size >= 24 || (size >= 18.66 && Number(style.fontWeight) >= 700) ? 3 : 4.5;
    if (ratio < needed) lowContrast.push(`${describe(element)} ${ratio.toFixed(2)}:1 < ${needed}`);
  }
  return { clippedText, overlappingControls, lowContrast, unjudgedContrast };
}
