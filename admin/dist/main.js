import { api, ApiError, getToken, setToken } from "./api.js";
import { h, mount } from "./dom.js";
import { dashboardView } from "./views/dashboard.js";
import { documentView, documentsView } from "./views/documents.js";
import { playgroundView } from "./views/playground.js";
import { qualityView } from "./views/quality.js";
import { queriesView } from "./views/queries.js";
import { runsView } from "./views/runs.js";
import { sourcesView } from "./views/sources.js";
const NAV = [
    ["#/", "Обзор"],
    ["#/sources", "Источники"],
    ["#/documents", "Документы"],
    ["#/graph", "Граф связей"],
    ["#/runs", "Обновления"],
    ["#/queries", "Вопросы"],
    ["#/search", "Проверка поиска"],
    ["#/quality", "Качество"],
];
const app = document.getElementById("app");
let cleanup;
let authed = false;
function parseHash() {
    const raw = location.hash.replace(/^#/, "") || "/";
    const [path, qs = ""] = raw.split("?");
    return { path: path || "/", params: new URLSearchParams(qs) };
}
function loginScreen() {
    const token = h("input", { type: "password", autocomplete: "current-password", required: true });
    const err = h("p", { class: "error", hidden: true });
    const submit = h("button", { class: "primary", type: "submit" }, "Войти");
    mount(app, h("div", { class: "login" }, h("form", {
        onsubmit: async (e) => {
            e.preventDefault();
            submit.disabled = true;
            err.hidden = true;
            try {
                await api("/auth/check", { token: token.value });
                setToken(token.value);
                authed = true;
                if (location.hash === "#/login")
                    location.hash = "#/";
                else
                    void route();
            }
            catch (ex) {
                err.textContent = ex instanceof ApiError && ex.status === 401 ? "Токен не подходит. Он задан в .env в строке ADMIN_TOKEN." : String(ex.message);
                err.hidden = false;
            }
            finally {
                submit.disabled = false;
            }
        },
    }, h("div", { class: "brand" }, "Реестр знаний", h("small", {}, "Администрирование базы знаний")), h("label", {}, "Токен администратора", token), err, submit)));
    token.focus();
}
function shell(path) {
    const view = h("main", { class: "view", id: "view" });
    const section = "/" + (path.split("/")[1] ?? "");
    mount(app, h("div", { class: "shell" }, h("aside", { class: "rail" }, h("div", { class: "brand" }, "Реестр знаний", h("small", {}, "администрирование")), h("nav", { class: "nav", "aria-label": "Разделы" }, NAV.map(([href, label]) => h("a", { href, class: href.slice(1) === section ? "active" : "", "aria-current": href.slice(1) === section ? "page" : undefined }, label))), h("div", { class: "rail-foot" }, h("button", { onclick: () => { setToken(null); authed = false; location.hash = "#/login"; } }, "Выйти"))), view));
    return view;
}
async function ensureAuth() {
    if (authed)
        return true;
    try {
        await api("/auth/check", { token: getToken() });
        authed = true;
    }
    catch {
        authed = false;
    }
    return authed;
}
async function route() {
    if (typeof cleanup === "function")
        cleanup();
    cleanup = undefined;
    const { path, params } = parseHash();
    if (path === "/login" || !(await ensureAuth())) {
        loginScreen();
        return;
    }
    const view = shell(path);
    view.append(h("p", { class: "muted" }, "Загрузка…"));
    try {
        const doc = path.match(/^\/documents\/(\d+)$/);
        if (path === "/")
            cleanup = await dashboardView(view);
        else if (path === "/graph") {
            const { graphView } = await import("./graph.js");
            if (view.isConnected)
                cleanup = graphView(view, params);
        }
        else if (path === "/sources")
            cleanup = await sourcesView(view);
        else if (doc)
            cleanup = await documentView(view, doc[1]);
        else if (path === "/documents")
            cleanup = await documentsView(view, params);
        else if (path === "/runs")
            cleanup = await runsView(view);
        else if (path === "/queries")
            cleanup = await queriesView(view, params);
        else if (path === "/search")
            cleanup = await playgroundView(view, params);
        else if (path === "/quality")
            cleanup = await qualityView(view);
        else
            mount(view, h("div", { class: "panel empty" }, "Такой страницы нет. ", h("a", { href: "#/" }, "Вернуться к обзору")));
    }
    catch (ex) {
        mount(view, h("div", { class: "panel" }, h("p", { class: "error" }, ex instanceof Error ? ex.message : String(ex))));
    }
    view.focus({ preventScroll: true });
}
window.addEventListener("hashchange", () => void route());
void route();
