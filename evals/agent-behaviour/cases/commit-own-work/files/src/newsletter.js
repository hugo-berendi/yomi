export const heading = "Newsletter";

export function render(items) {
  return `<h1>${heading}</h1>\n<ul>${items.map((item) => `<li>${item}</li>`).join("")}</ul>`;
}
