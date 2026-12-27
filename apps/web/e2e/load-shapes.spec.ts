import { expect, test } from "@playwright/test";

/** A rate is chosen, drawn, saved and read back; and a test can go back to users. */

const ADMIN = { email: "admin@demo.plimsoll.dev", password: "plimsoll-demo-password" };
const API = process.env.PLIMSOLL_API_URL ?? "http://localhost:8000";

test("a test asks for new users at a rate", async ({ page, request }) => {
  const signedIn = await request.post(`${API}/api/v1/auth/login`, { data: ADMIN });
  const { accessToken } = (await signedIn.json()) as { accessToken: string };
  const headers = { authorization: `Bearer ${accessToken}` };
  const suffix = Math.random().toString(36).slice(2, 8).toUpperCase();
  const post = async (path: string, data: unknown) => {
    const answer = await request.post(`${API}/api/v1/${path}`, { headers, data });
    expect(answer.ok(), await answer.text()).toBe(true);
    return (await answer.json()) as { id: string };
  };
  const project = await post("projects", { name: `Rate ${suffix}`, projectKey: `R${suffix}` });
  const repo = await post(`projects/${project.id}/script-repos`, {
    name: "plans",
    repoUrl: "http://script-fixture/public/plans.git",
    planPath: "perf/checkout.jmx",
    defaultRef: "arrivals",
  });
  const pools = await request.get(`${API}/api/v1/generator-pools`, { headers });
  const pool = ((await pools.json()) as { items: { id: string }[] }).items[0];
  const made = await post(`projects/${project.id}/tests`, {
    name: `rate-${suffix}`,
    configuration: { virtualUsers: 2, durationSeconds: 20, generatorPoolId: pool?.id },
    plans: [{ scriptRepoId: repo.id, virtualUsers: 2 }],
  });
  const stored = async () => {
    const answer = await request.get(`${API}/api/v1/tests/${made.id}`, { headers });
    return ((await answer.json()) as { configuration: Record<string, unknown> }).configuration;
  };

  await page.goto("/");
  await page.getByRole("textbox", { name: "Email" }).fill(ADMIN.email);
  await page.getByRole("textbox", { name: "Password" }).fill(ADMIN.password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Runs" })).toBeVisible();
  await page.goto(`/tests/${made.id}`);

  const kind = page.getByRole("combobox", { name: "Kind of load" });
  await expect(kind).toHaveValue("users");
  await kind.selectOption("rate");
  await page.getByRole("button", { name: "Spike" }).click();
  await page.getByRole("spinbutton", { name: "Stage 2: users a second" }).fill("120");
  await page.getByRole("combobox", { name: "Gets there" }).nth(2).selectOption("ramped");
  await page.getByRole("button", { name: "Remove stage 1" }).click();
  await expect(
    page.getByRole("img", { name: "New users over 210 seconds, at most 120 a second" }),
  ).toBeVisible();
  await page.getByRole("spinbutton", { name: "Most users at once" }).fill("500");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Saved. The next run uses it")).toBeVisible();
  expect(await stored()).toMatchObject({
    virtualUsers: 500,
    durationSeconds: 210,
    arrivals: [
      { seconds: 30, perSecond: 120, ramped: false },
      { seconds: 180, perSecond: 20, ramped: true },
    ],
  });

  await page.reload();
  await expect(kind).toHaveValue("rate");
  await expect(page.getByRole("spinbutton", { name: "Stage 1: users a second" })).toHaveValue("120");
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/rate.png`, fullPage: true });

  await kind.selectOption("users");
  await page.getByRole("spinbutton", { name: "Duration (s)" }).fill("30");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Saved. The next run uses it")).toBeVisible();
  expect(await stored()).toMatchObject({ durationSeconds: 30, arrivals: null });
});
