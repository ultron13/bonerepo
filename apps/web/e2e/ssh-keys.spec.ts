import { expect, test } from "@playwright/test";

const ADMIN = {
  email: "admin@demo.plimsoll.dev",
  password: "plimsoll-demo-password",
};
// GitHub's, as it publishes it.
const HOST_KEY =
  "github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl";
const FINGERPRINT = "SHA256:+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU";

test("an administrator sees by which key a Git host is known, and forgets it", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("textbox", { name: "Email" }).fill(ADMIN.email);
  await page.getByRole("textbox", { name: "Password" }).fill(ADMIN.password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("link", { name: "Targets and secrets" }).click();

  const name = `ssh-${Math.random().toString(36).slice(2, 8)}`;
  await page.getByRole("textbox", { name: "Name" }).fill(name);
  await page.getByLabel("Kind").selectOption("GIT_SSH_KEY");
  // More than one line, which an ordinary field would run together.
  const key = page.getByLabel("Private key");
  await key.fill("first line\nlast line\n");
  await expect(key).toHaveValue("first line\nlast line\n");
  await page.getByLabel("Host keys (optional)").fill(HOST_KEY);
  await page.getByRole("button", { name: "Store secret" }).click();

  const row = page.getByRole("listitem").filter({ hasText: name });
  await expect(row).toContainText(FINGERPRINT);
  page.on("dialog", (dialog) => void dialog.accept());
  await row.getByRole("button", { name: `Forget the host keys of ${name}` }).click();
  await expect(row).toContainText("not known yet");
  await row.getByRole("button", { name: `Delete ${name}` }).click();
  await expect(row).toHaveCount(0);
});
