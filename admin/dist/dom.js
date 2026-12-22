// Минимальный помощник для построения DOM без фреймворка.
export function h(tag, attrs = {}, ...children) {
    const el = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs)) {
        if (value === undefined || value === null || value === false)
            continue;
        if (key.startsWith("on") && typeof value === "function") {
            el.addEventListener(key.slice(2).toLowerCase(), value);
        }
        else if (key === "class") {
            el.className = String(value);
        }
        else if (key === "value" || key === "checked" || key === "disabled" || key === "selected") {
            el[key] = value;
        }
        else {
            el.setAttribute(key, value === true ? "" : String(value));
        }
    }
    append(el, children);
    return el;
}
export function append(el, children) {
    for (const child of children.flat(Infinity)) {
        if (Array.isArray(child))
            continue;
        if (child === null || child === undefined || child === false)
            continue;
        el.appendChild(typeof child === "string" || typeof child === "number" ? document.createTextNode(String(child)) : child);
    }
}
export function mount(target, ...children) {
    target.replaceChildren();
    append(target, children);
}
export function toast(message, kind = "ok") {
    const box = document.getElementById("toast");
    if (!box)
        return;
    const item = h("div", { class: kind === "err" ? "toast err" : "toast" }, message);
    box.appendChild(item);
    setTimeout(() => item.remove(), kind === "err" ? 7000 : 3500);
}
export function spinner() {
    return h("span", { class: "spinner", "aria-label": "Загрузка" });
}
