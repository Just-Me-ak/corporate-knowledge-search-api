// Клиент REST API. Токен администратора хранится в sessionStorage вкладки.
const TOKEN_KEY = "kb-admin-token";
export class ApiError extends Error {
    constructor(status, message) {
        super(message);
        this.status = status;
    }
}
export function getToken() {
    try {
        return sessionStorage.getItem(TOKEN_KEY) ?? "";
    }
    catch {
        return "";
    }
}
export function setToken(token) {
    try {
        if (token === null)
            sessionStorage.removeItem(TOKEN_KEY);
        else
            sessionStorage.setItem(TOKEN_KEY, token);
    }
    catch {
        /* приватный режим — работаем без сохранения */
    }
}
function errorText(body, status) {
    if (body && typeof body === "object" && "detail" in body) {
        const detail = body.detail;
        if (typeof detail === "string")
            return detail;
        if (Array.isArray(detail)) {
            return detail
                .map((d) => (d && typeof d === "object" && "msg" in d ? String(d.msg) : String(d)))
                .join("; ");
        }
    }
    return `Сервер ответил с ошибкой ${status}`;
}
export async function api(path, opts = {}) {
    const headers = { "X-Admin-Token": opts.token ?? getToken() };
    let body;
    if (opts.json !== undefined) {
        headers["Content-Type"] = "application/json";
        body = JSON.stringify(opts.json);
    }
    else if (opts.form) {
        body = opts.form;
    }
    let res;
    try {
        res = await fetch(path, { method: opts.method ?? (body ? "POST" : "GET"), headers, body });
    }
    catch {
        throw new ApiError(0, "Нет связи с сервером. Проверьте, что контейнер api запущен.");
    }
    if (res.status === 204)
        return undefined;
    const data = await res.json().catch(() => null);
    if (!res.ok) {
        if (res.status === 401 && path !== "/auth/check") {
            setToken(null);
            location.hash = "#/login";
        }
        throw new ApiError(res.status, errorText(data, res.status));
    }
    return data;
}
