import { expect, test } from "@playwright/test";

/** A test that runs by itself: made, understood, paused and deleted from its page. */

const ADMIN = { email: "admin@demo.plimsoll.dev", password: "plimsoll-demo-password" };
const API = process.env.PLIMSOLL_API_URL ?? "http://localhost:8000";

test.use({ timezoneId: "Europe/Berlin" });

test("a test is scheduled from its page", async ({ page, request }) => {
  const signedIn = await request.post(`${API}/api/v1/auth/login`, { data: ADMIN });
  const { accessToken } = (await signedIn.json()) as { accessToken: string };
  const headers = { authorization: `Bearer ${accessToken}` };
  const post = async (path: string, data: unknown) => {
    const answer = await request.post(`${API}/api/v1/${path}`, { headers, data });
    expect(answer.ok(), await answer.text()).toBe(true);
    return (await answer.json()) as { id: string };
  };
  const key = `S${Math.random().toString(36).slice(2, 8).toUpperCase()}`;
  const project = await post("projects", { name: `Schedule ${key}`, projectKey: key });
  const repo = await post(`projects/${project.id}/script-repos`, {
    name: "plans",
    repoUrl: "http://script-fixture/public/plans.git",
    planPath: "perf/checkout.jmx",
    defaultRef: "main",
  });
  const pools = await request.get(`${API}/api/v1/generator-pools`, { headers });
  const pool = ((await pools.json()) as { items: { id: string }[] }).items[0];
  const created = await post(`projects/${project.id}/tests`, {
    name: `nightly-${key}`,
    configuration: { virtualUsers: 2, durationSeconds: 20, generatorPoolId: pool?.id },
    plans: [{ scriptRepoId: repo.id, virtualUsers: 2 }],
  });

  await page.goto("/");
  await page.getByRole("textbox", { name: "Email" }).fill(ADMIN.email);
  await page.getByRole("textbox", { name: "Password" }).fill(ADMIN.password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Runs" })).toBeVisible();
  await page.goto(`/tests/${created.id}`);
  await expect(page.getByText("It runs only when somebody starts it.")).toBeVisible();

  await page.getByRole("combobox", { name: "How often" }).selectOption("WEEKDAYS");
  await page.getByLabel("Time", { exact: true }).fill("06:30");
  await expect(page.getByRole("textbox", { name: "Time zone" })).toHaveValue("Europe/Berlin");
  await page.getByRole("button", { name: "Add schedule" }).click();
  await expect(page.getByText("Monday to Friday at 06:30, Europe/Berlin")).toBeVisible();
  await expect(page.getByText(/Next, in your time: .*0?6:30.*Runs as admin@/)).toBeVisible();

  await page.getByRole("combobox", { name: "How often" }).selectOption("CRON");
  await page.getByRole("textbox", { name: /^Minute, hour/ }).fill("* * * * *");
  await page.getByRole("button", { name: "Add schedule" }).click();
  await expect(page.getByText("Runs have to be at least five minutes apart.")).toBeVisible();

  await page.getByRole("button", { name: "Pause" }).click();
  await expect(page.getByText("Off.")).toBeVisible();
  await page.getByRole("button", { name: "Resume" }).click();
  await expect(page.getByText(/Next, in your time/)).toBeVisible();
  await page.getByRole("button", { name: "Delete" }).click();
  await expect(page.getByText("It runs only when somebody starts it.")).toBeVisible();
});
