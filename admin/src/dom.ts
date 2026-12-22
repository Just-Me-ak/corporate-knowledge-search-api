// Минимальный помощник для построения DOM без фреймворка.

export type Child = Node | string | number | null | undefined | false | Child[];
type Attrs = Record<string, unknown>;

export function h<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  attrs: Attrs = {},
  ...children: Child[]
): HTMLElementTagNameMap[K] {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith("on") && typeof value === "function") {
      el.addEventListener(key.slice(2).toLowerCase(), value as EventListener);
    } else if (key === "class") {
      el.className = String(value);
    } else if (key === "value" || key === "checked" || key === "disabled" || key === "selected") {
      (el as unknown as Record<string, unknown>)[key] = value;
    } else {
      el.setAttribute(key, value === true ? "" : String(value));
    }
  }
  append(el, children);
  return el;
}

export function append(el: Node, children: Child[]): void {
  for (const child of children.flat(Infinity as 1) as Child[]) {
    if (Array.isArray(child)) continue;
    if (child === null || child === undefined || child === false) continue;
    el.appendChild(typeof child === "string" || typeof child === "number" ? document.createTextNode(String(child)) : child);
  }
}

export function mount(target: HTMLElement, ...children: Child[]): void {
  target.replaceChildren();
  append(target, children);
}

export function toast(message: string, kind: "ok" | "err" = "ok"): void {
  const box = document.getElementById("toast");
  if (!box) return;
  const item = h("div", { class: kind === "err" ? "toast err" : "toast" }, message);
  box.appendChild(item);
  setTimeout(() => item.remove(), kind === "err" ? 7000 : 3500);
}

export function spinner(): HTMLElement {
  return h("span", { class: "spinner", "aria-label": "Загрузка" });
}
