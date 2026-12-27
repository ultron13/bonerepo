import { expect, test } from "@playwright/test";

/** Somebody has the results of a repository's runs shown in GitHub, and turns it off again. */

const ADMIN = { email: "admin@demo.plimsoll.dev", password: "plimsoll-demo-password" };
const API = process.env.PLIMSOLL_API_URL ?? "http://localhost:8000";

test("a repository reports its results with a token that is chosen for it", async ({
  page,
  request,
}) => {
  const signedIn = await request.post(`${API}/api/v1/auth/login`, { data: ADMIN });
  const { accessToken } = (await signedIn.json()) as { accessToken: string };
  const headers = { authorization: `Bearer ${accessToken}` };
  const suffix = Math.random().toString(36).slice(2, 8).toUpperCase();
  const post = async (path: string, data: unknown) => {
    const answer = await request.post(`${API}/api/v1/${path}`, { headers, data });
    expect(answer.ok(), await answer.text()).toBe(true);
    return (await answer.json()) as { id: string };
  };
  const project = await post("projects", { name: `Told ${suffix}`, projectKey: `G${suffix}` });
  const repo = await post(`projects/${project.id}/script-repos`, {
    name: "plans",
    repoUrl: "http://script-fixture/public/plans.git",
    planPath: "perf/checkout.jmx",
  });
  await post("credentials", { name: `status-${suffix}`, kind: "GIT_TOKEN", secret: "a:b" });
  // A key for ssh is no token, and is not offered.
  await post("credentials", { name: `key-${suffix}`, kind: "GIT_SSH_KEY", secret: "x" });

  await page.goto("/");
  await page.getByRole("textbox", { name: "Email" }).fill(ADMIN.email);
  await page.getByRole("textbox", { name: "Password" }).fill(ADMIN.password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Runs" })).toBeVisible();
  await page.goto(`/projects/${project.id}`);

  await page.getByText("Results in GitHub: off").click();
  const token = page.getByRole("combobox", { name: "Token for plans" });
  await expect(token.getByRole("option", { name: `key-${suffix}` })).toHaveCount(0);
  await token.selectOption({ label: `status-${suffix}` });
  await expect(page.getByText("Results in GitHub: on")).toBeVisible();
  if (process.env.SHOTS) {
    await page.screenshot({ path: `${process.env.SHOTS}/github.png`, fullPage: true });
  }
  const kept = await request.get(`${API}/api/v1/script-repos/${repo.id}`, { headers });
  expect(((await kept.json()) as { verdictCredentialId: string }).verdictCredentialId).toBeTruthy();

  await token.selectOption({ label: "Do not report" });
  await expect(page.getByText("Results in GitHub: off")).toBeVisible();
});
