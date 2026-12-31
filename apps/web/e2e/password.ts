import { expect, type APIRequestContext } from "@playwright/test";

const API = process.env.PLIMSOLL_API_URL ?? "http://localhost:8000";

/** What somebody has who has signed in once: a password of their own, not the one they were
 * given. Over the API, for the tests that are about something else. */
export async function own(
  request: APIRequestContext,
  email: string,
  temporaryPassword: string,
): Promise<string> {
  const newPassword = `${temporaryPassword}-own`;
  const answer = await request.post(`${API}/api/v1/auth/login`, {
    data: { email, password: temporaryPassword, newPassword },
  });
  expect(answer.status()).toBe(200);
  return newPassword;
}
