import { expect, test } from "@playwright/test";

test("generates relay snippets and stages only a protected ComfyUI route", async ({
  page,
}) => {
  const existing = {
    domain: "existing.example.com",
    path: "/",
    target: "comfyui",
    tls: "internal",
  };
  let state = {
    enabled: true,
    revision: 4,
    pending: false,
    result: "ready",
    policy: { routes: [existing], nodes: [], groups: [], assignments: {} },
    targets: [{ id: "comfyui", name: "ComfyUI" }],
    applications: [],
    endpoints: [],
    credentials: [],
    probe_enabled: false,
  };
  let applies = 0;
  let preview: unknown;
  await page.route("**/api/v1/network", (route) =>
    route.fulfill({ json: state }),
  );
  await page.route("**/api/v1/network/preview", (route) => {
    preview = route.request().postDataJSON();
    return route.fulfill({ json: [{ engine: "caddy", text: "ComfyUI" }] });
  });
  await page.route("**/api/v1/network/apply", (route) => {
    const { policy } = route.request().postDataJSON();
    applies++;
    state = { ...state, revision: state.revision + 1, policy };
    return route.fulfill({ json: state });
  });

  await page.goto("/network");
  await page.getByLabel("Username").fill("nexus-e2e");
  await page.getByLabel("Password").fill("browser-fixture-password");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();

  const peer = page.locator("section", {
    has: page.getByRole("heading", { name: "Tailscale Peer Relay" }),
  });
  await peer.getByLabel("VPS tailnet hostname or tag").fill("tag:hk-relay");
  const selectors = peer.getByLabel("Both peers’ hostnames or tags");
  await selectors.fill("*");
  await expect(peer.getByText("Tailnet grant entry")).toHaveCount(0);
  await selectors.fill("home-comfy, remote-laptop");
  await peer.getByText("VPS command").click();
  await expect(peer.locator("pre:visible")).toContainText(
    "sudo tailscale set --relay-server-port=40000",
  );
  await peer.getByText("Tailnet grant entry").click();
  const grant = await peer.locator("pre:visible").last().innerText();
  expect(JSON.parse(grant)).toEqual({
    src: ["home-comfy", "remote-laptop"],
    dst: ["tag:hk-relay"],
    app: { "tailscale.com/cap/relay": [] },
  });

  const frp = page.locator("section", {
    has: page.getByRole("heading", { name: "FRP + Caddy · ComfyUI" }),
  });
  const vps = frp.getByLabel("VPS DNS name or IPv4");
  const hostname = frp.getByLabel("ComfyUI test hostname");
  const stage = frp.getByRole("button", {
    name: "Stage protected ComfyUI route",
  });
  await vps.fill("vps.example.com");
  await hostname.fill(existing.domain.toUpperCase() + ".");
  await expect(frp.getByRole("status")).toContainText("already has different");
  await expect(stage).toHaveCount(0);
  await hostname.fill("comfy-test.example.com");
  await frp.getByLabel("VPS loopback mapping port").fill("7000");
  await expect(stage).toHaveCount(0);
  await frp.getByLabel("VPS loopback mapping port").fill("18443");
  await frp.getByText("VPS · frps.toml").click();
  await frp.getByText("Home · frpc.toml").click();
  await frp.getByText("VPS · Caddy site block").click();
  const snippets = frp.locator("pre:visible");
  await expect(snippets.nth(0)).toContainText('proxyBindAddr = "127.0.0.1"');
  await expect(snippets.nth(1)).toContainText('serverAddr = "vps.example.com"');
  await expect(snippets.nth(1)).toContainText("localPort = 8443");
  await expect(snippets.nth(2)).toContainText(
    "tls_server_name comfy-test.example.com",
  );

  await stage.click();
  await expect(frp.getByRole("status")).toContainText(
    "Protected ComfyUI route",
  );
  await page.getByRole("button", { name: "Review changes" }).click();
  const apply = page.getByRole("button", { name: "Apply configuration" });
  await expect(apply).toBeEnabled();
  expect(applies).toBe(0);
  expect(preview).toMatchObject({
    revision: 4,
    policy: {
      routes: [
        existing,
        {
          domain: "comfy-test.example.com",
          target: "comfyui",
          tls: "internal",
          auth_required: true,
          auth_roles: ["administrator"],
        },
      ],
    },
  });
  await apply.click();
  await expect(page.getByText("Active revision 5")).toBeVisible();
  await expect(vps).toHaveValue("vps.example.com");
  await expect(hostname).toHaveValue("comfy-test.example.com");
  await expect(apply).toBeDisabled();
  expect(applies).toBe(1);
});
