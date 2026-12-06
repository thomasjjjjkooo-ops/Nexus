import { expect, test, type Page } from "@playwright/test";

const policy = {
  routes: [
    {
      domain: "existing.example.com",
      target: "comfyui",
      path: "/",
      tls: "internal",
    },
  ],
  nodes: [
    {
      name: "team-proxy",
      host: "proxy.example.com",
      port: 3128,
      protocol: "http",
      credential: null,
    },
  ],
  groups: [
    { name: "team", members: ["team-proxy", "direct"], selected: "team-proxy" },
  ],
  assignments: { "code-server": "team" },
};

test.beforeEach(async ({ page }) => {
  await page.route("**/api/v1/network", (route) =>
    route.fulfill({
      json: {
        enabled: true,
        revision: 1,
        pending: false,
        result: "ready",
        policy,
        targets: [
          { id: "comfyui", name: "ComfyUI" },
          { id: "code-server", name: "code-server" },
        ],
        applications: [
          { id: "comfyui", engine: "mihomo" },
          { id: "code-server", engine: "singbox" },
        ],
        endpoints: [
          { host: "proxy.example.com", port: 3128 },
          { host: "2001:db8::5", port: 1080 },
        ],
        credentials: ["work-proxy"],
        probe_enabled: false,
      },
    }),
  );
  await page.route("**/api/v1/network/preview", (route) =>
    route.fulfill({ json: [{ engine: "caddy", text: "Generated policy" }] }),
  );
  await page.goto("/network");
  await page.getByLabel("Username").fill("nexus-e2e");
  await page.getByLabel("Password").fill("browser-fixture-password");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
});

async function review(page: Page) {
  const request = page.waitForRequest("**/api/v1/network/preview");
  await page.getByRole("button", { name: "Review changes" }).click();
  await expect(
    page.getByRole("button", { name: "Apply configuration" }),
  ).toBeEnabled();
  return (await request).postDataJSON().policy;
}

test("stages protected HTTPS presets and builds a certificate-verified Cloudflare route", async ({
  page,
}) => {
  const ingress = page.locator("section", {
    has: page.getByRole("heading", { name: "Quick app access" }),
  });
  const preset = ingress.getByLabel("Access preset");
  const hostname = ingress.getByLabel("App hostname");
  const stage = ingress.getByRole("button", { name: "Stage app access rule" });
  await expect(hostname).toHaveValue("comfyui.nexus.localhost");
  await stage.click();
  await expect(stage).toBeDisabled();

  await preset.selectOption("private");
  await hostname.fill("desk.home.arpa");
  const subnets = ingress.getByLabel("Client subnets (CIDR)");
  await subnets.fill("0.0.0.0/0");
  await expect(stage).toBeDisabled();
  await subnets.fill("192.168.1.0/24, fd00::/64");
  await ingress.getByLabel("App to publish").selectOption("code-server");
  await stage.click();

  await preset.selectOption("public");
  await hostname.fill("EXISTING.EXAMPLE.COM.");
  await expect(ingress.getByRole("status")).toContainText(
    "already has different ingress rules",
  );
  await expect(stage).toBeDisabled();
  await hostname.fill("desktop.example.com");
  await stage.click();

  await preset.selectOption("cloudflare");
  await hostname.fill("comfy.example.com");
  await ingress.getByLabel("App to publish").selectOption("comfyui");
  await ingress.getByLabel("Nexus HTTPS port").fill("9443");
  await stage.click();
  await ingress.getByText("cloudflared ingress YAML").click();
  await expect(ingress.locator("pre")).toContainText(
    "service: https://127.0.0.1:9443",
  );
  await expect(ingress.locator("pre")).toContainText(
    "originServerName: comfy.example.com",
  );
  await expect(ingress.locator("pre")).toContainText(
    "httpHostHeader: comfy.example.com",
  );
  await expect(ingress.locator("pre")).toContainText(
    "caPool: /etc/cloudflared/nexus-ca.crt",
  );
  await expect(ingress.locator("pre")).toContainText("http_status:404");

  const protectedRoot = {
    auth_required: true,
    auth_roles: ["administrator"],
    path: "/",
  };
  expect((await review(page)).routes).toMatchObject([
    ...policy.routes,
    {
      ...protectedRoot,
      domain: "comfyui.nexus.localhost",
      target: "comfyui",
      tls: "internal",
      allow: [],
    },
    {
      ...protectedRoot,
      domain: "desk.home.arpa",
      target: "code-server",
      tls: "internal",
      allow: ["192.168.1.0/24", "fd00::/64"],
    },
    {
      ...protectedRoot,
      domain: "desktop.example.com",
      target: "code-server",
      tls: "public",
      allow: [],
    },
    {
      ...protectedRoot,
      domain: "comfy.example.com",
      target: "comfyui",
      tls: "internal",
      allow: [],
    },
  ]);
});

test("stages HTTP, SOCKS5, and direct egress without changing the other app", async ({
  page,
}) => {
  const egress = page.locator("section", {
    has: page.getByRole("heading", { name: "Quick application egress" }),
  });
  const preset = egress.getByLabel("Egress preset");
  const endpoint = egress.getByLabel("Authorized proxy endpoint");
  const stage = egress.getByRole("button", {
    name: "Stage application egress",
  });
  await preset.selectOption("http");
  await expect(stage).toBeDisabled();
  await endpoint.selectOption("proxy.example.com:3128");
  await stage.click();
  await expect(stage).toBeDisabled();
  let draft = await review(page);
  expect(draft.nodes).toEqual(policy.nodes);
  const httpGroups = [
    ...policy.groups,
    {
      name: "quick-comfyui",
      members: ["direct", "team-proxy"],
      selected: "team-proxy",
    },
  ];
  expect(draft.groups).toEqual(httpGroups);
  expect(draft.assignments).toEqual({
    "code-server": "team",
    comfyui: "quick-comfyui",
  });

  await preset.selectOption("socks5");
  await endpoint.selectOption("[2001:db8::5]:1080");
  await egress
    .getByLabel("Proxy credential reference")
    .selectOption("work-proxy");
  await stage.click();
  draft = await review(page);
  expect(draft.nodes).toEqual([
    ...policy.nodes,
    {
      name: "quick-comfyui-proxy",
      host: "2001:db8::5",
      port: 1080,
      protocol: "socks5",
      credential: "work-proxy",
    },
  ]);
  expect(draft.groups).toEqual([
    ...httpGroups,
    {
      name: "quick-comfyui-2",
      members: ["direct", "quick-comfyui-proxy"],
      selected: "quick-comfyui-proxy",
    },
  ]);
  expect(draft.assignments).toEqual({
    "code-server": "team",
    comfyui: "quick-comfyui-2",
  });

  await preset.selectOption("direct");
  await stage.click();
  const direct = await review(page);
  expect(direct.assignments).toEqual({
    "code-server": "team",
    comfyui: "direct",
  });
  expect(direct.nodes).toEqual(draft.nodes);
  expect(direct.groups).toEqual(draft.groups);

  await preset.selectOption("socks5");
  await stage.click();
  expect(await review(page)).toEqual(draft);
});
