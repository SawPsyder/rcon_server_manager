import { expect, test } from "@playwright/test";

test("first run, admin navigation and the public dashboard lifecycle", async ({ page, context }) => {
  const errors: string[] = [];
  context.on("weberror", (event) => errors.push(event.error().message));
  await page.addInitScript(() => Object.defineProperty(navigator, "clipboard", { value: undefined }));
  await page.route("**/api/servers", (route) =>
    route.fulfill({ status: 503, json: { detail: "Temporarily unavailable" } }), { times: 1 });
  await page.route("**/api/servers/1/status", (route) =>
    route.fulfill({ json: { online: true, players: 1, player_list: [] } })
  );
  await page.goto("/");
  await page.getByLabel("Email").fill("test@example.org");
  await page.getByLabel("Display name").fill("Account");
  await page.getByLabel("New password").fill("temporary-test-password");
  await page.getByLabel("ADMIN_PASSWORD").fill("browser-test-only");
  await page.getByRole("button", { name: "Create administrator" }).click();
  await expect(page.getByRole("alert")).toContainText("Temporarily unavailable");
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByRole("link", { name: "Open Test server" })).toBeVisible();
  await expect(page.getByText("Inactive fixture")).toHaveCount(0);
  const card = page.getByRole("link", { name: "Open Test server" });
  await card.getByRole("tab", { name: "30d" }).press("Enter");
  await expect(card.getByRole("tab", { name: "30d" })).toHaveAttribute("aria-selected", "true");
  for (const name of ["Players", "Servers", "Schedules", "Users", "Settings", "Account", "Dashboard"]) {
    await page.getByRole("link", { name, exact: true }).click();
    await expect(page.locator("nav a.active")).toHaveText(name);
  }
  await page.route("**/api/servers/1", (route) =>
    route.fulfill({ status: 503, json: { detail: "Server details unavailable" } }), { times: 1 });
  await page.getByRole("link", { name: "Open Test server" }).click();
  await expect(page.getByRole("alert")).toHaveText("Server details unavailable");
  await expect(page.getByText("No servers configured")).toHaveCount(0);
  await page.getByRole("button", { name: "Try again" }).click();
  await page.setViewportSize({ width: 375, height: 812 });
  const menu = page.getByRole("button", { name: "Menu" });
  await menu.click();
  await expect(page.getByRole("navigation", { name: "Main" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(menu).toBeFocused();
  await expect(menu).toHaveAttribute("aria-expanded", "false");
  await page.getByRole("button", { name: "Share", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Manage shares" });
  const dashboard = dialog.locator(".manage-shares-kind").filter({ hasText: "Stats dashboard" });
  await dashboard.getByText("Map ranking").click();
  const created = page.waitForResponse("**/api/servers/1/stats-share");
  await dashboard.getByText("Create link").click();
  const share = await (await created).json();
  expect(share.include_map_ranking).toBe(true);
  await expect(dashboard.getByText("Live", { exact: true })).toBeVisible();
  await expect(dashboard.getByLabel("Copy this link manually")).toHaveValue(
    new URL(share.url_path, page.url()).href
  );
  const bounds = await dialog.boundingBox();
  expect(bounds!.x).toBeGreaterThanOrEqual(0);
  expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(375);

  const viewer = await context.newPage();
  await viewer.clock.install();
  await viewer.setViewportSize({ width: 375, height: 812 });
  const privateRequests: string[] = [];
  viewer.on("request", (request) => {
    const path = new URL(request.url()).pathname;
    if (path.startsWith("/api/") && !path.startsWith("/api/public/")) privateRequests.push(path);
  });
  await viewer.goto(share.url_path + "?nobg=1&notitle=1");
  await expect(viewer.locator("h1")).toBeHidden();
  await expect(viewer.locator("body")).toHaveCSS("background-color", "rgba(0, 0, 0, 0)");
  const playerCells = viewer.getByRole("cell", { name: "Ada", exact: true });
  await expect(playerCells).toHaveCount(2);
  await expect(viewer.getByText("Precinct", { exact: true })).toBeVisible();
  expect(await viewer.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
  const chart = viewer.locator(".recharts-wrapper").first();
  await expect(chart).toBeVisible();
  const box = (await chart.boundingBox())!;
  const plot = (await chart.locator(".recharts-cartesian-grid").boundingBox())!;
  for (const edge of [0.02, 0.98]) {
    await viewer.mouse.move(plot.x + plot.width * edge, plot.y + plot.height / 2);
    const tooltip = viewer.locator(".chart-tooltip");
    await expect(tooltip).toContainText("Ada");
    await expect.poll(async () => {
      const rect = await tooltip.boundingBox();
      return rect && rect.x >= box.x && rect.x + rect.width <= box.x + box.width;
    }).toBe(true);
  }
  expect(privateRequests).toEqual([]);
  await dashboard.getByText("Map ranking", { exact: true }).click();
  await expect(dashboard.getByText("Map ranking updated")).toBeVisible();
  await viewer.clock.fastForward(61_000);
  await expect(viewer.getByText("Precinct", { exact: true })).toHaveCount(0);
  await expect(playerCells).toHaveCount(2);
  page.once("dialog", (dialog) => dialog.accept());
  await dashboard.getByText("Revoke").click();
  await expect(dashboard.getByText("Share revoked")).toBeVisible();
  await viewer.getByRole("tablist", { name: "Chart timespan" }).getByText("7d").click();
  await expect(viewer.getByText(/invalid or has been revoked/)).toBeVisible();
  await expect(viewer.locator("table")).toHaveCount(0);
  // Another tab revokes the link while this popover is still open.
  await dashboard.getByText("Create link").click();
  await expect(dashboard.getByText("Live", { exact: true })).toBeVisible();
  const endpoint = "/api/servers/1/stats-share";
  expect((await page.request.delete(endpoint)).status()).toBe(204);
  await dashboard.getByText("Map ranking", { exact: true }).click();
  await expect(dashboard.getByRole("status")).toContainText("share link changed");
  await expect(dashboard.getByText("Off", { exact: true })).toBeVisible();
  expect((await page.request.get(endpoint)).status()).toBe(404);
  await page.keyboard.press("Escape");
  await page.route("**/api/servers/1/status", (route) => route.fulfill({ status: 404 }));
  await page.getByRole("button", { name: "Refresh", exact: true }).first().click();
  await expect(page.getByRole("alert")).toContainText("no longer have access");
  await expect(page.getByRole("button", { name: "Share", exact: true })).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("saved filters recover when a game or server becomes unavailable", async ({ page }) => {
  const login = await page.request.post("/api/auth/login", {
    data: { email: "map@example.org", password: "browser-map-user" },
  });
  expect((await login.json()).user.server_ids).toEqual([4]);
  await page.goto("/?game=retired&q=Island");
  await expect(page.getByRole("link", { name: "Open Island" })).toBeVisible();
  await expect(page).toHaveURL("/?q=Island");
  await page.goto("/players?server=3&page=5&q=Ada");
  await expect(page).toHaveURL("/players?q=Ada");
  await page.goto("/?game=palworld");
  await expect(page.getByRole("link", { name: "Open Island" })).toBeVisible();
  await expect(page).toHaveURL("/?game=palworld");
});

test("an account with only inactive grants can sign in without exposing old links", async ({ page }) => {
  for (const path of [
    "/api/public/charts/inactive-chart/meta",
    "/api/public/charts/inactive-chart/stats",
    "/api/public/stats/inactive-dashboard/meta",
    "/api/public/stats/inactive-dashboard/chart",
    "/api/public/stats/inactive-dashboard/roster",
    "/api/public/stats/inactive-dashboard/leaderboard",
    "/api/public/stats/inactive-dashboard/map-stats",
  ]) {
    const response = await page.request.get(path);
    expect(response.status()).toBe(404);
    expect(await response.json()).toEqual({ detail: "Not found" });
  }
  const login = await page.request.post("/api/auth/login", {
    data: { email: "operator@example.org", password: "browser-operator" },
  });
  expect((await login.json()).user.server_ids).toEqual([]);
  await page.goto("/server/3");
  await expect(page.getByRole("heading", { name: "Server unavailable" })).toBeVisible();
  await page.getByRole("link", { name: "Back to overview" }).click();
  await expect(page.getByRole("heading", { name: "No servers assigned" })).toBeVisible();
  await expect(page.getByText("Inactive fixture")).toHaveCount(0);
});

test("missing map assets return 404 while the current basemap is served", async ({ request }) => {
  expect((await request.get("/retired/map.webp")).status()).toBe(404);
  expect((await request.get("/retired/ATTRIBUTION.txt")).status()).toBe(404);
  const map = await request.get("/palworld/palpagos-map.webp");
  expect(map.status()).toBe(200);
  expect(map.headers()["content-type"]).toBe("image/webp");
});

test("the full-screen map protects replacement links and clears a lost grant", async ({ page }) => {
  const login = await page.request.post("/api/auth/login", {
    data: { email: "map@example.org", password: "browser-map-user" },
  });
  expect(login.ok()).toBe(true);
  await page.clock.install();
  await page.setViewportSize({ width: 375, height: 812 });
  await page.addInitScript(() => Object.defineProperty(navigator, "clipboard", { value: undefined }));
  let state = 200;
  await page.route("**/api/servers/4/palworld/world", (route) => {
    if (state !== 200) return route.fulfill({ status: state, json: { detail: "Map unavailable" } });
    return route.fulfill({ json: {
      enabled: true, snapshot_time: "02:03", players: [], base_camps: [],
      workers: [], wild_pals: [], npcs: [], otomo_pals: [],
    } });
  });
  await page.goto("/server/4/map");
  await expect(page.getByText("Snapshot 02:03")).toBeVisible();
  await page.getByRole("button", { name: "Share map" }).click();
  const dialog = page.getByRole("dialog", { name: "Manage shares" });
  await dialog.getByText("Create link").click();
  await expect(dialog.getByLabel("Copy this link manually")).toHaveValue(/\/share\/m\//);
  const path = "/api/servers/4/map-share";
  expect((await page.request.delete(path)).status()).toBe(204);
  const replacement = await (await page.request.post(path)).json();
  page.once("dialog", (dialog) => dialog.accept());
  await dialog.getByText("Revoke").click();
  await expect(dialog.getByRole("status")).toContainText("share link changed");
  expect((await (await page.request.get(path)).json()).token).toBe(replacement.token);
  await dialog.getByText("Copy link").click();
  await expect(dialog.getByLabel("Copy this link manually")).toHaveValue(
    new URL(replacement.url_path, page.url()).href
  );
  await page.keyboard.press("Escape");
  state = 503;
  await page.clock.fastForward(5_100);
  await expect(page.getByText(/Showing the last snapshot/)).toBeVisible();
  state = 404;
  await page.clock.fastForward(15_100);
  await expect(page.getByRole("alert")).toContainText("Map unavailable");
  await expect(page.getByText("Snapshot 02:03")).toHaveCount(0);
});

test("a rate limit on an embedded chart offers retry", async ({ page }) => {
  await page.route("**/api/public/charts/example/meta", (route) =>
    route.fulfill({ status: 429, json: { detail: "Too many requests" } }), { times: 1 });
  await page.goto("/share/c/example");
  await expect(page.getByText(/Too many requests/)).toBeVisible();
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByText(/invalid or has been revoked/)).toBeVisible();
});

test("sign-in validation shows the field and hides rejected inputs", async ({ page }) => {
  await page.route("**/api/auth/config", (route) =>
    route.fulfill({ json: { bootstrap_available: false, turnstile_enabled: false } }));
  await page.route("**/api/auth/login", (route) => route.fulfill({
    status: 422,
    json: { detail: [{ loc: ["body", "password"], msg: "Value is too long", input: "private" }] },
  }));
  await page.goto("/login");
  await page.getByLabel("Email").fill("test@example.org");
  await page.getByLabel("Password", { exact: true }).fill("private");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("alert")).toHaveText("Password — Value is too long");
  await expect(page.locator("body")).not.toContainText("private");
});

test("an outdated page bundle can recover with a reload", async ({ page }) => {
  await page.route("**/assets/SharedChartPage-*.js", (route) =>
    route.fulfill({ status: 404 }), { times: 1 });
  await page.goto("/share/c/counts");
  await page.getByRole("button", { name: "Reload page" }).click();
  await expect(page.locator(".recharts-wrapper")).toBeVisible();
});

test("a live map retries temporary failures and clears revoked snapshots", async ({ page }) => {
  await page.clock.install();
  await page.route("**/api/public/maps/live/meta", (route) =>
    route.fulfill({ json: { server_name: "Island" } }));
  let requests = 0;
  await page.route("**/api/public/maps/live/world", (route) => {
    requests++;
    if (requests === 1) return route.fulfill({ status: 429, json: { detail: "Too many requests" } });
    if (requests === 2) return route.fulfill({ json: {
      enabled: true, snapshot_time: "01:02", players: [], base_camps: [],
      workers: [], wild_pals: [], npcs: [], otomo_pals: [],
    } });
    if (requests === 3) return route.fulfill({ status: 503 });
    return route.fulfill({ status: 404 });
  });
  await page.goto("/share/m/live");
  await expect(page.getByText("Too many requests")).toBeVisible();
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByText("Snapshot 01:02")).toBeVisible();
  await page.clock.fastForward(5_100);
  await expect(page.getByText(/Showing the last snapshot/)).toBeVisible();
  await expect(page.getByText("Snapshot 01:02")).toBeVisible();
  await page.clock.fastForward(15_100);
  await expect(page.getByText(/invalid or has been revoked/)).toBeVisible();
  await expect(page.getByText("Snapshot 01:02")).toHaveCount(0);
  await page.clock.fastForward(60_100);
  expect(requests).toBe(4);
});

test("embedded dashboards report their content height as it grows and shrinks", async ({ page }) => {
  await page.route("**/embed-test", (route) => route.fulfill({
    contentType: "text/html",
    body: `<script>
      window.addEventListener("message", (event) => {
        if (event.origin !== location.origin || event.data.type !== "rcon:stats:resize") return;
        document.querySelector("iframe").height = event.data.height;
      });
    </script><iframe width="380" height="1800" src="/share/s/embedded?nobg=1"></iframe>`,
  }));
  await page.goto("/embed-test");
  const frame = page.frameLocator("iframe");
  await expect(frame.getByText("No tracked players yet")).toBeVisible();
  await expect(frame.getByText("No map-tagged playtime in this range yet.")).toBeVisible();
  const height = async () => Number(await page.locator("iframe").getAttribute("height"));
  const content = frame.locator(".shared-stats-page");
  await expect.poll(height).toBeLessThan(1800);
  await expect.poll(async () => (await height()) - Math.ceil((await content.boundingBox())!.height)).toBe(0);
  const original = await height();
  // Simulate content arriving after the initial data load.
  await content.evaluate((element) => { element.style.paddingBottom = "200px"; });
  await expect.poll(height).toBe(original + 200);
  await content.evaluate((element) => { element.style.paddingBottom = ""; });
  await expect.poll(height).toBe(original);
});

test("count-only shares omit player names even on hover", async ({ page }) => {
  await page.goto("/share/c/counts?nobg=1&notitle=1");
  await page.locator(".recharts-wrapper").hover();
  await expect(page.locator(".chart-tooltip")).toBeVisible();
  await expect(page.locator(".chart-tooltip-name")).toHaveCount(0);
  await expect(page.locator("body")).not.toContainText("Ada");
});
