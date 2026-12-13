import { expect, test, type Page } from "@playwright/test";
import { randomUUID, randomBytes } from "node:crypto";
import path from "node:path";

// Runs against a live backend populated by scripts/run_demo.py.
const READ_KEY = process.env.AFR_E2E_API_KEY ?? "";
const WRITE_KEY = process.env.AFR_E2E_WRITE_KEY ?? "";
const SHOTS = process.env.AFR_E2E_SCREENSHOTS ? path.resolve(process.cwd(), "../docs/screenshots") : null;

test.skip(!READ_KEY, "AFR_E2E_API_KEY (read scope) is required");

async function login(page: Page) {
  await page.goto("/");
  await page.getByLabel("API key").fill(READ_KEY);
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(page.getByRole("heading", { name: "Agent Floor" })).toBeVisible();
}

async function shot(page: Page, name: string) {
  if (SHOTS) await page.screenshot({ path: path.join(SHOTS, `${name}.png`), fullPage: false });
}

// Filter by the demo agent so other data in the database (e.g. load tests) cannot push the run off page one.
async function openRun(page: Page, name: string, agentId: string) {
  await page.goto(`/runs?agent_id=${encodeURIComponent(agentId)}`);
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name: new RegExp(name) })).toBeVisible();
}

test("key gate rejects an invalid key", async ({ page }) => {
  await page.goto("/");
  await page.getByLabel("API key").fill("afr_not_a_real_key");
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(page.getByRole("alert")).toContainText("rejected");
});

test("overview shows run counts, pending approval and live connection", async ({ page }) => {
  await login(page);
  await expect(page.getByTestId("live-status")).toContainText("live");
  await page.goto("/overview");
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
  await expect(page.getByText("Pending approvals (informational)")).toBeVisible();
  await expect(page.getByText("deploy demo-service v2 to production").first()).toBeVisible();
  await expect(page.getByText(/Estimate, not a bill/)).toBeVisible();
  await shot(page, "overview");
});

test("failed run: nested tree, retries, evidence-backed alerts and read-only replay", async ({ page }) => {
  await login(page);
  await openRun(page, "flaky: sync issues", "demo-flaky-agent");
  const tree = page.getByTestId("span-tree");
  await expect(tree.getByText("issue_tracker.fetch")).toHaveCount(6);
  await expect(tree.getByText("attempt 6")).toBeVisible();
  await shot(page, "run-tree");

  await page.getByRole("tab", { name: /Alerts/ }).click();
  const dets = page.getByTestId("detections");
  await expect(dets.getByText("repeated_tool_failure").first()).toBeVisible();
  await expect(dets.getByText("repeated_auth_failures")).toBeVisible();
  await expect(dets.locator("a[href^='/events/']").first()).toBeVisible();

  const timelineRequests: string[] = [];
  page.on("request", (r) => { if (r.url().includes("/api/")) timelineRequests.push(`${r.method()} ${r.url()}`); });
  await page.getByRole("tab", { name: "Replay" }).click();
  await expect(page.getByText(/Tools are not re-executed/)).toBeVisible();
  await expect(page.getByTestId("replay-current-type")).toHaveText("RUN_STARTED");
  await page.getByRole("button", { name: "Step forward" }).click();
  await expect(page.getByTestId("replay-current-type")).toHaveText("TASK_STARTED");
  await page.getByRole("button", { name: "Step backward" }).click();
  await expect(page.getByTestId("replay-current-type")).toHaveText("RUN_STARTED");
  await page.getByLabel("Jump to event").fill("4");
  await page.getByLabel("Jump to event").press("Enter");
  await expect(page.getByTestId("replay-current-type")).toHaveText("TOOL_CALL_FAILED");
  await shot(page, "replay");
  // Replay only reads: no POST/PUT/DELETE requests were issued.
  expect(timelineRequests.filter((r) => !r.startsWith("GET "))).toEqual([]);
});

test("interrupted run is shown as interrupted, not invented as failed", async ({ page }) => {
  await login(page);
  await openRun(page, "crashy: long migration", "demo-crashy-agent");
  await expect(page.getByTestId("span-tree").getByText("interrupted").first()).toBeVisible();
  await expect(page.getByText("never_completed").first()).toBeVisible();
  await page.getByRole("tab", { name: "Timeline" }).click();
  await shot(page, "timeline");
});

test("costs page labels estimates and lists unpriced calls", async ({ page }) => {
  await login(page);
  await page.getByRole("link", { name: "Costs" }).click();
  await expect(page.getByText("Estimates only.")).toBeVisible();
  await expect(page.getByText("demo/demo-model-large")).toBeVisible();
  await shot(page, "costs");
  await page.getByRole("link", { name: "Errors & alerts" }).click();
  await expect(page.getByText("Rule-based detections")).toBeVisible();
  await shot(page, "errors");
});

test.describe("with write key", () => {
  test.skip(!WRITE_KEY, "AFR_E2E_WRITE_KEY (write scope) is required");

  function event(runId: string, seq: number, type: string, status: string, name: string, extra: object = {}) {
    return {
      event_id: randomUUID(), schema_version: "1.0", agent_id: "demo-e2e-agent", session_id: "demo-e2e",
      run_id: runId, trace_id: randomBytes(16).toString("hex"), span_id: randomBytes(8).toString("hex"),
      parent_span_id: null, event_type: type, timestamp: new Date().toISOString(), sequence_number: seq,
      status, name, metadata: { demo: true, producer_id: "e2e" }, ...extra,
    };
  }

  test("live SSE update shows a new run and recorded HTML stays inert", async ({ page, request }) => {
    await login(page);
    await page.goto("/runs");
    await expect(page.getByTestId("live-status")).toContainText("live");
    const runId = `run-e2e-${randomUUID()}`;
    const evil = `<img src=x onerror="window.__pwned=1">e2e-${runId.slice(-6)}`;
    const res = await request.post("/api/events", {
      headers: { Authorization: `Bearer ${WRITE_KEY}` },
      data: event(runId, 0, "RUN_STARTED", "started", evil),
    });
    expect(res.status()).toBeLessThan(300);
    // Appears without reloading the page (SSE-driven refetch).
    await expect(page.getByText(evil)).toBeVisible({ timeout: 10_000 });
    await page.getByText(evil).click();
    await expect(page.getByRole("heading", { name: /e2e-/ })).toBeVisible();
    expect(await page.evaluate(() => (window as unknown as { __pwned?: number }).__pwned)).toBeUndefined();
    expect(await page.locator("img[src='x']").count()).toBe(0);
  });
});
