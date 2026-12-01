import { request, type FullConfig } from "@playwright/test";
import { resetContactSlots, SES_MOCK_URL } from "./helpers";

/** Waits for the stack (nginx -> API -> SES mock) and starts from a clean mailbox. */
export default async function globalSetup(config: FullConfig): Promise<void> {
  const baseURL = config.projects[0].use.baseURL ?? "https://localhost:8443";
  const context = await request.newContext({ baseURL, ignoreHTTPSErrors: true });
  const deadline = Date.now() + 60_000;
  let lastError = "not attempted";
  try {
    for (;;) {
      try {
        const [site, health, mock] = await Promise.all([
          context.get("/"),
          context.get("/api/health"),
          context.get(`${SES_MOCK_URL}/__health`)
        ]);
        if (site.ok() && health.ok() && mock.ok()) break;
        lastError = `site ${site.status()}, api ${health.status()}, ses-mock ${mock.status()}`;
      } catch (error) {
        lastError = (error as Error).message;
      }
      if (Date.now() > deadline) {
        throw new Error(`The e2e stack is not ready (${lastError}). Run "npm run stack:up" first.`);
      }
      await new Promise(resolve => setTimeout(resolve, 1_000));
    }
    await context.delete(`${SES_MOCK_URL}/__emails`);
  } finally {
    await context.dispose();
  }
  await resetContactSlots();
}
