import { expect, test } from "@playwright/test";

test("a granted operator can switch Dune regions without carrying over a location", async ({ page }) => {
  const login = await page.request.post("/api/auth/login", {
    data: { email: "operator@example.org", password: "browser-operator" },
  });
  expect(login.ok()).toBe(true);
  const servers = await (await page.request.get("/api/servers")).json();
  expect(servers.map((server: { id: number }) => server.id)).toEqual([3]);
  expect((await page.request.get("/api/servers/1/shares")).status()).toBe(404);
  await page.route("**/api/servers/3/status", (route) =>
    route.fulfill({ json: { online: true, server_type: "dune", player_list: [] } }));

  // Hold a slow response for the old region until the new map is visible.
  let release!: () => void;
  const firstRegion = new Promise<void>((resolve) => { release = resolve; });
  const forces: boolean[] = [];
  await page.route("**/api/servers/3/dune/**", async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    if (url.pathname.endsWith("/markers")) {
      const map = url.searchParams.get("map");
      if (map === "HaggaBasin") await firstRegion;
      const name = map === "HaggaBasin" ? "Previous region" : "Current region";
      return route.fulfill({ json: { ok: true, map, markers: [
        { id: "1", fls: "ABC", name, online: true, x: 0, y: 0 },
      ] } });
    }
    if (url.pathname.endsWith("/locations")) {
      return route.fulfill({ json: { ok: true, locations: [] } });
    }
    if (url.pathname.endsWith("/status")) {
      return route.fulfill({ json: { ok: true, maps: [{ map: "Survival_1", players: 1 }] } });
    }
    if (url.pathname.endsWith("/partitions")) {
      return route.fulfill({ json: { ok: true, partitions: [
        { map: "Survival_1", partition_id: 8, dimension: 1, ready: true, server_id: "live", players: 1 },
      ] } });
    }
    if (url.pathname.endsWith("/park")) {
      forces.push(req.postDataJSON().force);
      if (forces.length === 1) {
        return route.fulfill({ json: { ok: false, requires_confirmation: true, players: 1 } });
      }
      return route.fulfill({ status: 503, json: { detail: "Server busy" } });
    }
    return route.abort();
  });

  await page.goto("/server/3");
  await expect(page.getByRole("link", { name: "Users", exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "Add location" }).click();
  const viewport = page.locator(".dune-map .pw-map-viewport");
  await viewport.click();
  await page.getByPlaceholder("Name (e.g. Hagga outpost)").fill("Draft");
  const stale = page.waitForResponse("**/markers?map=HaggaBasin");
  await page.getByRole("button", { name: "Deep Desert" }).click();
  await expect(page.getByText(/New spot/)).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Add location" })).toBeVisible();
  await expect(page.locator(".dune-player-row")).toContainText("Current region");
  release();
  await (await stale).finished();
  await expect(page.locator(".dune-player-row")).toContainText("Current region");

  await page.getByRole("button", { name: "Instances", exact: true }).click();
  page.once("dialog", (dialog) => dialog.accept());
  await page.getByRole("button", { name: "Park", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("Server busy");
  expect(forces).toEqual([false, true]);
});
