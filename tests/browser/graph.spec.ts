import { expect, test } from "@playwright/test";

const base = {
  doc_number: null, doc_date: null, doc_type: "order", source_name: "Реестр приказов",
  superseded_by: null, older_versions: [], relations: [], referenced_by: [],
};
const order = {
  ...base, id: 20, title: "Приказ об изменении порядка закупок",
  relations: [
    { relation: "amends", target_document_id: 8, target_number: "17", target_title: "Порядок закупок" },
    ...[1, 2, 3, 4].map(n => ({ relation: "revokes", target_document_id: null, target_number: String(n) })),
  ],
};
const rules = {
  ...base, id: 8, title: "Порядок закупок",
  referenced_by: [{ id: 20, title: order.title, relation: "amends" }],
};
test.beforeEach(async ({ page }) => {
  await page.route("**/auth/check", route => route.fulfill({ json: {} }));
  await page.route("**/graph/documents?*", route => {
    const q = new URL(route.request().url()).searchParams.get("q") || "";
    const json = [order, rules].filter(d => d.title.includes(q)).map(d => ({
      id: d.id, title: d.title, links: d.relations.length + d.referenced_by.length,
    }));
    return route.fulfill({ json });
  });
  await page.route("**/documents/*?compact=true", route => {
    const path = new URL(route.request().url()).pathname;
    return route.fulfill({ json: path === "/documents/20" ? order : rules });
  });
});

test("различает ссылки, меняет центр и сохраняет направление", async ({ page }) => {
  await page.goto("/#/graph");
  await expect(page.getByText("Связи с документами · 5")).toBeVisible();
  await page.getByRole("button", {name: "Далее"}).click();
  await page.getByRole("button", {name: /Отменяет.*№ 4/}).click();
  await expect(page.getByText(/По этим реквизитам/)).toBeVisible();
  await expect(page.getByText("В центр графа")).toHaveCount(0);
  await page.getByLabel("Фильтр связей").selectOption("resolved");
  await page.getByRole("button", {name: /Изменяет/}).click();
  await page.getByText("В центр графа").click();
  await expect(page).toHaveURL(/graph\?doc=8$/);
  await expect(page.getByRole("button", {name: /Изменён документом/})).toBeVisible();
  await expect(page.getByText("Открыть карточку")).toHaveAttribute("href", "#/documents/8");
});

test("поиск на узком экране и открытие по прямой ссылке", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 850 });
  await page.goto("/#/graph?doc=8");
  await expect(page.getByText("Связи с документами · 1")).toBeVisible();
  await page.getByRole("searchbox").fill("Нет совпадений");
  await expect(page.getByLabel("Документ в центре")).toContainText("Ничего не найдено");
  await page.getByRole("searchbox").fill("Приказ");
  await page.getByLabel("Документ в центре").selectOption("20");
  await expect(page.getByText("Связи с документами · 5")).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
});

test("предупреждает о расхождении реквизитов с заголовком", async ({ page }) => {
  await page.route("**/documents/20?compact=true", r => r.fulfill({
    json: { ...order, title: "Приказ № 17/о от 12.03.2026", doc_number: "ер", doc_date: "2012-12-29" },
  }));
  await page.goto("/#/graph?doc=20");
  await expect(page.getByText("Проверьте реквизиты")).toBeVisible();
  await expect(page.getByText(/расходятся с заголовком/)).toContainText("№ ер от 29.12.2012");
});

test("пустая база и ошибка доступа к документу", async ({ page }) => {
  await page.route("**/graph/documents?*", r => r.fulfill({json: []}));
  await page.goto("/#/graph");
  await expect(page.getByText("В базе ещё нет документов.")).toBeVisible();
  await page.route("**/documents/24?compact=true", r => r.fulfill({status: 404, json: {detail: "Документ не найден"}}));
  await page.goto("/#/graph?doc=24");
  await expect(page.getByRole("alert")).toHaveText("Документ не найден");
});
