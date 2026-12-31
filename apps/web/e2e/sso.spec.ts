import { expect, test, type Page } from "@playwright/test";

/**
 * Single sign-on, from the browser.
 *
 * The API tests prove the flow is correct. This proves it is reachable: the
 * first version of this shipped with a callback that redirected to a page
 * which did not exist, so every check passed and nobody could actually sign in.
 */

const ADMIN = {
  email: "admin@demo.plimsoll.dev",
  password: "plimsoll-demo-password",
};
const ISSUER = "http://idp-fixture:8082";
// Not the one that the API's tests clear: whoever made a project cannot be deleted.
const DOMAIN = "browser.example.com";

async function signInWithPassword(page: Page): Promise<void> {
  await page.goto("/");
  await page.getByRole("textbox", { name: "Email" }).fill(ADMIN.email);
  await page.getByRole("textbox", { name: "Password" }).fill(ADMIN.password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Runs" })).toBeVisible();
}

test("an administrator turns on single sign-on and somebody signs in with it", async ({
  page,
  context,
}) => {
  const suffix = Math.random().toString(36).slice(2, 8);
  await signInWithPassword(page);

  await page.getByRole("link", { name: "Single sign-on" }).click();
  await expect(
    page.getByRole("heading", { name: "Single sign-on" }),
  ).toBeVisible();

  await page.getByRole("textbox", { name: "Issuer" }).fill(ISSUER);
  await page
    .getByRole("textbox", { name: "Client ID" })
    .fill(`browser-${suffix}`);
  await page.getByRole("textbox", { name: "Client secret" }).fill("a-secret");
  await page
    .getByRole("textbox", { name: "Allowed email domains" })
    .fill(DOMAIN);
  await page
    .getByRole("textbox", { name: "Administrator group" })
    .fill("plimsoll-admins");
  await page.getByRole("button", { name: "Turn on single sign-on" }).click();

  // The link to hand to the organisation, which is what makes this usable.
  const startUrl = await page.locator("p.select-all").innerText();
  expect(startUrl).toContain("/api/v1/auth/oidc/");

  try {
    // A different browser, because the point is somebody else arriving.
    const guest = await context.browser()!.newContext();
    const guestPage = await guest.newPage();
    const email = `browser-${suffix}@${DOMAIN}`;

    // The provider fixture is told who is about to sign in. A real provider
    // would ask them; the API builds the authorize URL, so there is nowhere in
    // this journey for a test to say it otherwise.
    const told = await guestPage.request.post(
      "http://idp-fixture:8082/control",
      {
        data: { plimsoll_email: email },
      },
    );
    expect(told.ok()).toBeTruthy();

    await guestPage.goto(startUrl);
    await expect(
      guestPage.getByRole("heading", { name: "Runs" }),
    ).toBeVisible();

    // A viewer: they were not put in the administrators group.
    await expect(guestPage.getByRole("link", { name: "People" })).toHaveCount(
      0,
    );

    const as = async (groups: string) => {
      await guestPage.request.post("http://idp-fixture:8082/control", {
        data: { plimsoll_email: email, plimsoll_groups: groups },
      });
      await guestPage.goto(startUrl);
      await expect(guestPage.getByRole("heading", { name: "Runs" })).toBeVisible();
    };

    // A role for a group in the whole organisation, given on this page.
    await page.getByRole("textbox", { name: /^Group Exactly/ }).fill(`eng-${suffix}`);
    await page.getByRole("textbox", { name: "Name to show" }).fill(`Engineers ${suffix}`);
    await page
      .getByRole("combobox", { name: "Role of the group in the organisation" })
      .selectOption("TESTER");
    await page.getByRole("button", { name: "Add group" }).click();
    const engineers = page.getByRole("listitem").filter({ hasText: `eng-${suffix}` });
    await expect(engineers).toContainText("Nobody signed in from it yet");
    // The settings were not touched by that, and are still filled in.
    await expect(page.getByRole("textbox", { name: "Administrator group" })).toHaveValue(
      "plimsoll-admins",
    );

    // Another client ID is a question for whoever types it, before it is saved.
    const client = page.getByRole("textbox", { name: "Client ID" });
    const warning = page.getByText("everybody is known by their email address once more");
    await expect(warning).toHaveCount(0);
    await client.fill("another");
    await expect(warning).toBeVisible();
    await client.fill(`browser-${suffix}`);
    await expect(warning).toHaveCount(0);

    // Somebody of that group makes a project, and gives it to a group of their own by
    // picking it from the list of theirs.
    await page
      .getByRole("combobox", { name: `Role of the group Engineers ${suffix}` })
      .selectOption("PERFORMANCE_ENGINEER");
    await expect(engineers.getByRole("combobox")).toHaveValue("PERFORMANCE_ENGINEER");
    await as(`eng-${suffix},pay-${suffix}`);
    await guestPage.getByRole("link", { name: "Projects" }).click();
    await guestPage.getByRole("textbox", { name: "Name" }).fill(`Team ${suffix}`);
    await guestPage.getByRole("textbox", { name: "Project key" }).fill(`T${suffix}`);
    await guestPage.getByRole("button", { name: "Create project" }).click();
    await guestPage.getByRole("link", { name: `T${suffix}`.toUpperCase() }).click();
    await guestPage.getByRole("button", { name: `pay-${suffix}` }).click();
    await guestPage.getByRole("textbox", { name: "Name to show" }).fill("Payments");
    await guestPage.getByRole("button", { name: "Add group" }).click();
    const payments = guestPage.getByRole("listitem").filter({ hasText: "Payments" });
    // Nobody is known to be in it until they next sign in.
    await expect(payments.last()).toContainText("Nobody signed in from it yet");

    const address = guestPage.url();
    await as(`eng-${suffix},pay-${suffix}`);
    await guestPage.goto(address);
    await expect(payments.last()).toContainText("1 person signed in from it");
    await guestPage.getByRole("button", { name: "Close to everybody but members" }).click();
    await expect(guestPage.getByText(/still sees it.*Payments \(1 person\)/)).toBeVisible();
    await guestPage.getByRole("button", { name: "Leave it open" }).click();

    // The session ends while something is typed. It is said on the page, which stays.
    const slug = new URL(startUrl).pathname.split("/").at(-2);
    const ends = async () => {
      await guestPage.route("**/api/v1/**", (route) =>
        route.fulfill({
          status: 401,
          headers: {
            "access-control-allow-origin": new URL(address).origin,
            "access-control-allow-credentials": "true",
            "access-control-allow-headers": "authorization,content-type",
            "access-control-allow-methods": "GET,POST,PUT,PATCH,DELETE",
          },
          json: {
            error: {
              code: "UNAUTHENTICATED",
              message: "ended",
              requestId: "x",
              details: route.request().url().endsWith("/refresh") ? { signInAgain: slug } : {},
            },
          },
        }),
      );
      await guestPage.getByRole("button", { name: "Close to everybody but members" }).click();
      await expect(guestPage.getByText("Your sign-in has ended.")).toBeVisible();
      await guestPage.unroute("**/api/v1/**");
    };
    await guestPage.getByRole("textbox", { name: "Name to show" }).fill("Not saved yet");
    await ends();
    // Beside it, in a new tab, and what was typed is still there.
    const [beside] = await Promise.all([
      guest.waitForEvent("page"),
      guestPage.getByRole("link", { name: "Use a new tab" }).click(),
    ]);
    await expect(beside.getByRole("heading", { name: "Runs" })).toBeVisible();
    await beside.close();
    await guestPage.evaluate(() => window.dispatchEvent(new Event("focus")));
    await expect(guestPage.getByText("Your sign-in has ended.")).toHaveCount(0);
    await expect(guestPage.getByRole("textbox", { name: "Name to show" })).toHaveValue(
      "Not saved yet",
    );
    // Or in the same tab, which leads back to the page.
    await guestPage.getByRole("button", { name: "Leave it open" }).click();
    await ends();
    await guestPage.getByRole("button", { name: "Sign in again" }).click();
    await expect(guestPage.getByRole("heading", { name: `Team ${suffix}` })).toBeVisible();
    expect(guestPage.url()).toBe(address);

    // Where a role comes from, and the way back from one that was chosen here.
    await page.getByRole("link", { name: "← Runs" }).click();
    await page.getByRole("link", { name: "People" }).click();
    const them = page.getByRole("listitem").filter({ hasText: email });
    await expect(them).toContainText(`Engineer with the group Engineers ${suffix}. Confirmed`);
    await expect(them.getByRole("combobox")).toHaveValue("");
    await them.getByRole("combobox").selectOption("ORG_ADMIN");
    await expect(them).toContainText("Administrator with the group");
    await them.getByRole("combobox").selectOption("");
    await expect(them).toContainText("Engineer with the group");
    // The address is given to somebody else at the provider. They do not get in, and an
    // administrator says here who it is.
    await guestPage.request.post("http://idp-fixture:8082/control", {
      data: {
        plimsoll_email: email,
        plimsoll_sub: `new-${suffix}`,
        plimsoll_groups: `eng-${suffix}`,
      },
    });
    await guestPage.goto(startUrl);
    await expect(guestPage.getByText(/Ask an administrator/)).toBeVisible();
    await page.reload();
    await expect(them).toContainText("another account than before");
    page.once("dialog", (dialog) => void dialog.accept());
    await them.getByRole("button", { name: "Somebody new" }).click();
    const former = page.getByRole("listitem").filter({ hasText: "former-" }).filter({
      hasText: email,
    });
    await expect(former).toContainText("SUSPENDED");
    await expect(former).not.toContainText("another account than before");
    await guestPage.goto(startUrl);
    await expect(guestPage.getByRole("heading", { name: "Runs" })).toBeVisible();
    await guest.close();

    // Taking the group's role away, which is asked first.
    await page.getByRole("link", { name: "← Runs" }).click();
    // Quicker than the list, which still shows what was so when this page was last open.
    await page.route("**/api/v1/organization-groups", async (route) => {
      await new Promise((done) => setTimeout(done, 1_500));
      await route.continue();
    });
    await page.getByRole("link", { name: "Single sign-on" }).click();
    page.once("dialog", (dialog) => {
      expect(dialog.message()).toContain("1 person may lose it");
      void dialog.accept();
    });
    await engineers.getByRole("button", { name: /^Remove/ }).click();
    await expect(engineers).toHaveCount(0);
  } finally {
    // The provider remembers what it was told, for whoever signs in next.
    await page.request.post("http://idp-fixture:8082/control", { data: {} });
    // Said before it is done: this person has no password.
    await page.getByRole("button", { name: "Turn off" }).click();
    await expect(
      page.getByText(/can no longer sign in, because they have no password/),
    ).toBeVisible();
    await page.getByRole("button", { name: "Turn it off now" }).click();
    await expect(page.getByText("No provider is configured")).toBeVisible();
  }
});

test("the sign-in page offers single sign-on without a password", async ({
  page,
}) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Single sign-on" }).click();
  await expect(
    page.getByRole("textbox", { name: "Organisation" }),
  ).toBeVisible();
  await expect(page.getByRole("textbox", { name: "Password" })).toHaveCount(0);

  await page.getByRole("button", { name: "Use a password instead" }).click();
  await expect(page.getByRole("textbox", { name: "Password" })).toBeVisible();
});

test("whoever the provider knows is sent there, and not let in by a password", async ({ page }) => {
  // What the API answers is tested there. This is whether somebody finds the way.
  await page.route(/\/api\/v1\/auth\/login$/, (route) =>
    route.fulfill({
      status: 403,
      headers: {
        "access-control-allow-origin": new URL(page.url()).origin,
        "access-control-allow-credentials": "true",
      },
      json: {
        error: {
          code: "PERMISSION_DENIED",
          message: "You sign in through your organisation's identity provider.",
          details: { signInWith: "acme" },
          requestId: "-",
        },
      },
    }),
  );
  await page.goto("/");
  await page.getByRole("textbox", { name: "Email" }).fill("ada@example.com");
  await page.getByRole("textbox", { name: "Password" }).fill("what they had before");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByText("You sign in through your organisation's")).toBeVisible();
  await expect(page.getByRole("link", { name: "Continue to your provider" })).toHaveAttribute(
    "href",
    /\/api\/v1\/auth\/oidc\/acme\/start$/,
  );
});
