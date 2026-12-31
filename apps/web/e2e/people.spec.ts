import { expect, test, type Page } from "@playwright/test";

import { own } from "./password";

/**
 * Adding a colleague, and taking their access away again.
 *
 * The part worth a browser test is the temporary password: it is returned
 * once and never again, so if the interface does not put it in front of the
 * administrator at that moment, the invited account is unreachable and the
 * only fix is to delete it and start over.
 */

const ADMIN = {
  email: "admin@demo.plimsoll.dev",
  password: "plimsoll-demo-password",
};

async function signIn(
  page: Page,
  email: string,
  password: string,
): Promise<void> {
  await page.goto("/");
  await page.getByRole("textbox", { name: "Email" }).fill(email);
  await page.getByRole("textbox", { name: "Password" }).fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
}

async function choose(page: Page, password: string, again = password): Promise<void> {
  await expect(page.getByRole("heading", { name: "Choose your password" })).toBeVisible();
  await page.getByRole("textbox", { name: "New password" }).fill(password);
  await page.getByRole("textbox", { name: "Once more" }).fill(again);
  await page.getByRole("button", { name: "Save and sign in" }).click();
}

test("an invited colleague can sign in, and deactivation takes it back", async ({
  page,
}) => {
  const suffix = Math.random().toString(36).slice(2, 8);
  const email = `colleague-${suffix}@example.com`;

  await signIn(page, ADMIN.email, ADMIN.password);
  await expect(page.getByRole("heading", { name: "Runs" })).toBeVisible();
  await page.getByRole("link", { name: "People" }).click();
  await expect(page.getByText(ADMIN.email)).toBeVisible();
  await expect(page.getByRole("heading", { name: "People" })).toBeVisible();

  await page.getByRole("textbox", { name: "Email" }).fill(email);
  await page.getByRole("textbox", { name: "Name" }).fill(`Colleague ${suffix}`);
  await page.getByRole("button", { name: "Add person" }).click();

  const password = await page.locator("p.select-all").innerText();
  expect(password.length).toBeGreaterThan(16);
  await expect(page.getByText(email)).toBeVisible();

  // A different browser context, because the point is a second person signing
  // in rather than this session changing identity.
  const guest = await page.context().browser()!.newContext();
  const guestPage = await guest.newPage();
  await signIn(guestPage, email, password);
  // Whoever passed it on has read it, so it is good for this alone.
  await choose(guestPage, "mine and nobody else's");
  await expect(guestPage.getByRole("heading", { name: "Runs" })).toBeVisible();
  // A viewer, so the directory is not theirs to see.
  await expect(guestPage.getByRole("link", { name: "People" })).toHaveCount(0);

  const row = page.locator("li").filter({ hasText: email });
  await row.getByRole("button", { name: "Deactivate" }).click();
  await expect(row.getByRole("button", { name: "Reactivate" })).toBeVisible();
  await guest.close();

  // A fresh browser, because that is what the assertion is about. The access
  // token already in the other one stays valid until it expires -- fifteen
  // minutes, and deliberately so: verifying every request against the
  // database is what stateless tokens exist to avoid. What deactivation ends
  // immediately is the ability to obtain another one, which is why the
  // refresh path refuses and the token families are revoked.
  const returning = await page.context().browser()!.newContext();
  const returningPage = await returning.newPage();
  await signIn(returningPage, email, "mine and nobody else's");
  await expect(returningPage.getByText(/incorrect|not active/i)).toBeVisible();
  await returning.close();
});

test("whoever is deactivated leaves keys behind, and the page says which", async ({
  page,
  request,
}) => {
  const suffix = Math.random().toString(36).slice(2, 8);
  const API = process.env.PLIMSOLL_API_URL ?? "http://localhost:8000";
  const signedIn = async (credentials: { email: string; password: string }) => {
    const answer = await request.post(`${API}/api/v1/auth/login`, { data: credentials });
    return { authorization: `Bearer ${(await answer.json()).accessToken}` };
  };
  const invited = await (
    await request.post(`${API}/api/v1/users`, {
      headers: await signedIn(ADMIN),
      data: { email: `leaver-${suffix}@example.com`, name: `Leaver ${suffix}`, orgRole: "ORG_ADMIN" },
    })
  ).json();
  const key = `left-behind-${suffix}`;
  await request.post(`${API}/api/v1/api-keys`, {
    headers: await signedIn({
      email: invited.email,
      password: await own(request, invited.email, invited.temporaryPassword),
    }),
    data: { name: key, scopes: ["admin.system"] },
  });

  await signIn(page, ADMIN.email, ADMIN.password);
  await page.getByRole("link", { name: "People" }).click();
  await expect(page.getByText(ADMIN.email)).toBeVisible();
  const row = page.locator("li").filter({ hasText: invited.email });
  await expect(row).not.toContainText(key);
  await row.getByRole("button", { name: "Deactivate" }).click();
  await expect(row).toContainText(`API keys that Leaver ${suffix} made still work`);
  await expect(row).toContainText(`${key} · administers the organisation`);

  page.once("dialog", (dialog) => dialog.accept());
  await row.getByRole("button", { name: `Revoke ${key}` }).click();
  await expect(row).not.toContainText(key);
});

test("a password can be changed, and one that is forgotten is replaced", async ({
  browser,
  page,
  request,
}) => {
  const suffix = Math.random().toString(36).slice(2, 8);
  const email = `forgets-${suffix}@example.com`;
  await signIn(page, ADMIN.email, ADMIN.password);
  await page.getByRole("link", { name: "People" }).click();
  await expect(page.getByText(ADMIN.email)).toBeVisible();
  await page.getByRole("textbox", { name: "Email" }).fill(email);
  await page.getByRole("textbox", { name: "Name" }).fill(`Forgets ${suffix}`);
  await page.getByRole("button", { name: "Add person" }).click();
  const first = await own(request, email, await page.locator("p.select-all").innerText());
  await page.getByRole("button", { name: "Dismiss" }).click();
  // Nobody replaces their own: they change it.
  const admin = page.locator("li").filter({ hasText: ADMIN.email });
  await expect(admin.getByRole("button", { name: "Deactivate" })).toBeVisible();
  await expect(admin.getByRole("button", { name: /^New password/ })).toHaveCount(0);

  const theirs = await (await browser.newContext()).newPage();
  await signIn(theirs, email, first);
  await theirs.getByRole("link", { name: "Your password" }).click();
  const change = async (current: string, chosen: string, again = chosen) => {
    await theirs.getByRole("textbox", { name: "Current password" }).fill(current);
    await theirs.getByRole("textbox", { name: "New password" }).fill(chosen);
    await theirs.getByRole("textbox", { name: "Once more" }).fill(again);
    await theirs.getByRole("button", { name: "Change password" }).click();
  };
  await change(first, "one of my own", "one of my owm");
  await expect(theirs.getByText("The two are not the same.")).toBeVisible();
  await change(first, "too short");
  await expect(theirs.getByText("A password has at least 12 characters.")).toBeVisible();
  await change("not the one", "one of my own");
  await expect(theirs.getByText("The current password is not right.")).toBeVisible();
  await change(first, "one of my own");
  await expect(theirs.getByRole("status")).toContainText("Your password is changed.");
  // This session goes on, and not with what it had before.
  await theirs.reload();
  await expect(theirs.getByRole("heading", { name: "Your password" })).toBeVisible();
  await expect(theirs.getByText(`For ${email}`)).toBeVisible();

  page.once("dialog", (dialog) => dialog.accept());
  await page.getByRole("button", { name: `New password for Forgets ${suffix}` }).click();
  await expect(page.getByText(`The old password of Forgets ${suffix} no longer works`)).toBeVisible();
  const second = await page.locator("p.select-all").innerText();

  const later = await (await browser.newContext()).newPage();
  await signIn(later, email, "one of my own");
  await expect(later.getByText("Email or password is incorrect.")).toBeVisible();
  await later.getByRole("textbox", { name: "Password" }).fill(second);
  await later.getByRole("button", { name: "Sign in" }).click();
  await choose(later, "another of my own", "something else");
  await expect(later.getByText("The two are not the same.")).toBeVisible();
  await choose(later, "another of my own");
  await expect(later.getByRole("heading", { name: "Runs" })).toBeVisible();
});

test("whoever has the same password in two organisations is asked which", async ({ page }) => {
  // What the API answers is tested there. This is whether somebody finds the way.
  const sent: { organization?: string }[] = [];
  await page.route(/\/api\/v1\/auth\/login$/, async (route) => {
    const body = route.request().postDataJSON();
    sent.push(body);
    const chosen = body.organization === "globex";
    await route.fulfill({
      status: chosen ? 401 : 409,
      headers: {
        "access-control-allow-origin": new URL(page.url()).origin,
        "access-control-allow-credentials": "true",
      },
      json: {
        error: {
          code: chosen ? "UNAUTHENTICATED" : "CONFLICT",
          message: chosen ? "Email or password is incorrect." : "Choose which.",
          details: chosen
            ? {}
            : {
                organizations: [
                  { slug: "acme", name: "Acme & Sons" },
                  { slug: "globex", name: "Globex" },
                ],
              },
          requestId: "-",
        },
      },
    });
  });
  await page.goto("/");
  await page.getByRole("textbox", { name: "Email" }).fill("ada@example.com");
  await page.getByRole("textbox", { name: "Password" }).fill("the same in both");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Which organisation?" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Acme & Sons" })).toBeVisible();
  await page.getByRole("button", { name: "Globex" }).click();
  await expect(page.getByText("Email or password is incorrect.")).toBeVisible();
  expect(sent.map(({ organization }) => organization)).toEqual([undefined, "globex"]);
});
