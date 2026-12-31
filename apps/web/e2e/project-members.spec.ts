import { expect, test, type APIRequestContext, type Browser, type Page } from "@playwright/test";

import { own } from "./password";

/**
 * Closing a project, and letting one person back in.
 *
 * What each role may do is tested against the API. This is what a person sees: what
 * closing does is said before it is done, somebody from outside finds nothing, and a
 * viewer is not offered what would be refused.
 */

const ADMIN = { email: "admin@demo.plimsoll.dev", password: "plimsoll-demo-password" };
const API = process.env.PLIMSOLL_API_URL ?? "http://localhost:8000";

async function invite(request: APIRequestContext, name: string) {
  const signedIn = await request.post(`${API}/api/v1/auth/login`, { data: ADMIN });
  const { accessToken } = (await signedIn.json()) as { accessToken: string };
  const email = `${name.toLowerCase().replace(" ", "-")}@example.com`;
  const invited = await request.post(`${API}/api/v1/users`, {
    headers: { authorization: `Bearer ${accessToken}` },
    data: { email, name, orgRole: "PERFORMANCE_ENGINEER" },
  });
  const { temporaryPassword } = (await invited.json()) as { temporaryPassword: string };
  return { email, name, password: await own(request, email, temporaryPassword) };
}

async function open(browser: Browser, who: { email: string; password: string }): Promise<Page> {
  const page = await (await browser.newContext()).newPage();
  await page.goto("/");
  await page.getByRole("textbox", { name: "Email" }).fill(who.email);
  await page.getByRole("textbox", { name: "Password" }).fill(who.password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Runs" })).toBeVisible();
  return page;
}

test("a project is closed, and one person is let in", async ({ browser, request }) => {
  const tag = Math.random().toString(36).slice(2, 8);
  const lead = await invite(request, `Lead ${tag}`);
  const other = await invite(request, `Other ${tag}`);

  const theirs = await open(browser, lead);
  await theirs.getByRole("link", { name: "Projects" }).click();
  await theirs.getByRole("textbox", { name: "Name" }).fill(`Quiet ${tag}`);
  await theirs.getByRole("textbox", { name: "Project key" }).fill(`Q${tag}`);
  await theirs.getByRole("button", { name: "Create project" }).click();
  await theirs.getByRole("link", { name: `Q${tag}`.toUpperCase() }).click();
  await expect(theirs.getByRole("heading", { name: `Quiet ${tag}` })).toBeVisible();
  // Whoever makes one administers it.
  await expect(theirs.getByRole("combobox", { name: `Role of ${lead.name}` })).toHaveValue(
    "PROJECT_ADMIN",
  );
  const address = theirs.url();

  const mine = await open(browser, other);
  await mine.goto(address);
  await expect(mine.getByRole("heading", { name: `Quiet ${tag}` })).toBeVisible();
  await expect(mine.getByRole("heading", { name: "Who can see it" })).toHaveCount(0);

  await theirs.getByRole("button", { name: "Close to everybody but members" }).click();
  await expect(theirs.getByText(/loses? sight of this project/)).toBeVisible();
  // Saying no leaves it as it was.
  await theirs.getByRole("button", { name: "Leave it open" }).click();
  await expect(theirs.getByText(/^Open: everybody/)).toBeVisible();
  await theirs.getByRole("button", { name: "Close to everybody but members" }).click();
  await theirs.getByRole("button", { name: "Close it now" }).click();
  await expect(theirs.getByText(/^Closed: only its members/)).toBeVisible();

  await mine.reload();
  await expect(mine.getByText("No such project.")).toBeVisible();

  await theirs.getByRole("textbox", { name: "Email" }).fill(other.email);
  await theirs.getByRole("button", { name: "Add member" }).click();
  await expect(theirs.getByRole("combobox", { name: `Role of ${other.name}` })).toHaveValue(
    "VIEWER",
  );

  await mine.reload();
  await expect(mine.getByRole("heading", { name: `Quiet ${tag}` })).toBeVisible();
  await expect(mine.getByText("Members only")).toBeVisible();
  // An engineer in the organisation, and here a viewer.
  await expect(mine.getByRole("heading", { name: "Performance tests" })).toBeVisible();
  await expect(mine.getByRole("button", { name: "Connect repository" })).toHaveCount(0);

  await theirs
    .getByRole("combobox", { name: `Role of ${other.name}` })
    .selectOption("PERFORMANCE_ENGINEER");
  await expect(async () => {
    await mine.reload();
    await expect(mine.getByRole("button", { name: "Connect repository" })).toBeVisible({
      timeout: 2_000,
    });
  }).toPass();

  // Left closed, it would stop the migration from being taken back.
  theirs.once("dialog", (dialog) => void dialog.accept());
  await theirs.getByRole("button", { name: "Open to the organisation" }).click();
  await expect(theirs.getByText(/^Open: everybody/)).toBeVisible();
});
