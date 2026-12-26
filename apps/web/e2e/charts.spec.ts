import { expect, test, type Page } from "@playwright/test";

/** How a run went, while it goes on and afterwards. */

const ADMIN = { email: "admin@demo.plimsoll.dev", password: "plimsoll-demo-password" };
const API = process.env.PLIMSOLL_API_URL ?? "http://localhost:8000";

// The seeded one, which goes on for five minutes: long enough to be looked at twice.
const DEMO_TEST = "69ffbc76-dd35-53f5-bf27-28e63611180a";

async function signIn(page: Page): Promise<void> {
  await page.goto("/");
  await page.getByRole("textbox", { name: "Email" }).fill(ADMIN.email);
  await page.getByRole("textbox", { name: "Password" }).fill(ADMIN.password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Runs" })).toBeVisible();
}

test("a run is drawn as it goes on, and a reload keeps what was drawn", async ({
  page,
  request,
}) => {
  test.setTimeout(240_000);
  const signedIn = await request.post(`${API}/api/v1/auth/login`, { data: ADMIN });
  const { accessToken } = (await signedIn.json()) as { accessToken: string };
  const headers = { authorization: `Bearer ${accessToken}` };
  const started = await request.post(`${API}/api/v1/tests/${DEMO_TEST}/runs`, { headers });
  expect(started.ok(), await started.text()).toBeTruthy();
  const { id } = (await started.json()) as { id: string };

  try {
    await signIn(page);
    await page.goto(`/runs/${id}`);
    for (const title of ["Response time", "Errors", "Throughput", "Active users"]) {
      await expect(page.getByRole("img", { name: new RegExp(`^${title} over the run`) })).toBeVisible(
        { timeout: 150_000 },
      );
    }
    await page.getByText("The same as a table").click();
    const rows = page.getByRole("table", { name: "Over time" }).locator("tbody tr");
    await expect.poll(() => rows.count(), { timeout: 60_000 }).toBeGreaterThan(3);
    const first = await rows.first().innerText();
    const drawn = await rows.count();

    await page.reload();
    await page.getByText("The same as a table").click();
    await expect(rows.first()).toBeVisible();
    expect(await rows.count()).toBeGreaterThanOrEqual(drawn);
    expect(await rows.first().innerText()).toBe(first);

    // One transaction in place of all of them.
    const choose = page.getByRole("combobox", { name: "Show" });
    const names = await choose.locator("option").allInnerTexts();
    expect(names.length).toBeGreaterThan(1);
    await choose.selectOption({ label: names[1] });
    await expect(page.getByRole("img", { name: /^Response time/ })).toBeVisible();

    // Moved through without a mouse.
    await page.getByRole("img", { name: /^Response time/ }).focus();
    await expect(page.getByText(/^(Latest|At the end), /)).toBeVisible();
    await page.keyboard.press("ArrowLeft");
    await expect(page.getByText(/^(Latest|At the end), /)).toHaveCount(0);
  } finally {
    await request.post(`${API}/api/v1/runs/${id}/cancel`, { headers });
  }
});
